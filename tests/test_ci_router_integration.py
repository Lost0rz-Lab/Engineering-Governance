try:
    from tests.ci_router_test_helpers import *
except ImportError:
    from ci_router_test_helpers import *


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

    def test_explicit_command_evidence_preserves_depth_and_selection(self):
        for mode in ("domain", "lightweight"):
            cfg = self.cfg(mode)
            old = self.plan(cfg, ["src/worker.py"])
            cfg["tests"][2]["evidence_kind"] = "command"
            plan = self.plan(cfg, ["src/worker.py"])
            self.assertEqual(old["selected_lane_ids"], plan["selected_lane_ids"])
            self.assertEqual(plan["lane_specs"][2]["tier"], "V2")
            self.assertEqual(plan["lane_specs"][2]["evidence_kind"], "command")
            self.assertNotIn("evidence_kind", plan["lane_specs"][1])
            for value in ("junit", "anything", None, True):
                cfg["tests"][2]["evidence_kind"] = value
                with self.assertRaisesRegex(ci.RouteError, "INVALID_V2_EVIDENCE_KIND"):
                    ci.validate_preview_catalog(cfg)
            cfg["tests"][2]["evidence_kind"] = "command"
            cfg["tests"][0]["evidence_kind"] = "command"
            with self.assertRaisesRegex(ci.RouteError, "INVALID_V2_EVIDENCE_KIND"):
                ci.validate_preview_catalog(cfg)

    def test_import_only_alternatives_are_conditional_and_keep_independent_routes(self):
        cfg = self.import_fanout_config()
        def plan(paths, proven, trust="internal", stage="ready", events=None):
            events = events or {path:[{"status":"modified","git_status":"M"}] for path in paths}
            cls = ci.classification_preview(cfg, paths, "a"*40, "b"*40, "c"*64,
                                            change_events=events, import_only_paths=proven)
            return ci.accepted_v2_plan(cfg, cls, "refs/remotes/origin/main",
                                      ".github/ci-capabilities-v2.json", stage=stage, source_trust=trust)
        p = plan(["src/worker.py"], ["src/worker.py"])
        self.assertEqual(p["plan_status"], "READY_FOR_HOST_REVIEW")
        self.assertEqual(set(p["selected_lane_ids"]), {"lint","unit","integration","collection"})
        self.assertEqual(p["import_only_substitutions"]["fanout"]["paths"], ["src/worker.py"])
        self.assertEqual(p["pruned_lane_ids"], [])
        p = plan(["src/worker.py","src/other.py"], ["src/worker.py","src/other.py"])
        self.assertIn("other-test", p["selected_lane_ids"])  # direct route preserved
        for p in (plan(["src/worker.py"], []),
                  plan(["src/worker.py","src/other.py"], ["src/worker.py"]),
                  plan(["src/worker.py"], ["src/worker.py"], events={
                      "src/worker.py":[{"status":"added","git_status":"A"}]})):
            self.assertIn("fanout", p["selected_lane_ids"])
            self.assertNotIn("import_only_substitutions", p)
        self.assertNotIn("import_only_substitutions",
                         plan(["src/worker.py"], ["src/worker.py"], "fork"))
        self.assertNotIn("import_only_substitutions",
                         plan(["src/worker.py"], ["src/worker.py"], stage="milestone"))
        # A stricter existing policy must retain the original V3 obligation.
        cfg["minimum_levels"] = [{"paths":["src/worker.py"],"minimum_level":{"ready":"V3"}}]
        p = plan(["src/worker.py"], ["src/worker.py"])
        self.assertIn("fanout", p["selected_lane_ids"])
        self.assertNotIn("import_only_substitutions", p)
        cfg.pop("minimum_levels")
        # An independent root requiring fanout keeps it even for a proven import edit.
        cfg["tests"].append({**cfg["tests"][-1], "id":"consumer", "requires":["fanout"]})
        cfg["tests"][-1].pop("import_only_alternatives")
        self.assertIn("fanout", plan(["src/worker.py"], ["src/worker.py"])["selected_lane_ids"])
        cfg["tests"].pop()
        cfg["tests"][-1]["import_only_alternatives"] = ["integration","other-test"]
        with self.assertRaisesRegex(ci.RouteError, "INVALID_V2_IMPORT_ONLY_ALTERNATIVES"):
            ci.validate_preview_catalog(cfg)

    def test_committed_import_only_plan_uses_git_proof_not_worktree(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            def git(*args):
                return subprocess.check_output(["git","-C",d,*args],text=True).strip()
            git("init","-q","-b","main")
            git("config","user.name","test")
            git("config","user.email","test@example.invalid")
            (repo/".github").mkdir()
            (repo/"src").mkdir()
            (repo/".github/ci-capabilities-v2.json").write_text(json.dumps(self.import_fanout_config()))
            source = repo/"src/worker.py"
            source.write_text("from old.adapter import api\nvalue = api.load()\n")
            git("add","-A")
            git("commit","-qm","base")
            base=git("rev-parse","HEAD")
            git("update-ref","refs/remotes/origin/main",base)
            git("symbolic-ref","refs/remotes/origin/HEAD","refs/remotes/origin/main")
            source.write_text("from new.adapter import api\nvalue = api.load()\n")
            git("commit","-qam","import")
            head=git("rev-parse","HEAD")
            def invoke():
                result=subprocess.run([sys.executable,str(SCRIPT),"accepted-plan","--repo-root",d,
                                       "--trusted-ref","auto","--head",head],capture_output=True,text=True)
                self.assertEqual(result.returncode,0,result.stderr)
                return json.loads(result.stdout)
            self.assertIn("fanout",invoke()["import_only_substitutions"])
            source.write_text("from new.adapter import api\nvalue = api.load(1)\n")
            self.assertIn("fanout",invoke()["import_only_substitutions"])  # committed bytes
            git("commit","-qam","behavior")
            head=git("rev-parse","HEAD")
            p=invoke()
            self.assertIn("fanout",p["selected_lane_ids"])
            self.assertNotIn("import_only_substitutions",p)

    def test_committed_v2_routes_read_name_status_once_and_preserve_evidence(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            def git(*argv):
                return subprocess.check_output(["git", "-C", d, *argv], text=True).strip()
            git("init", "-q", "-b", "main")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.invalid")
            (repo / ".github").mkdir()
            (repo / "src").mkdir()
            path = ".github/ci-capabilities-v2.json"
            (repo / path).write_text(json.dumps(self.cfg()))
            (repo / "src/old.py").write_text("rename_me = 1\n")
            (repo / "src/delete.py").write_text("delete_me = 2\n")
            (repo / "src/mode.py").write_text("mode = 3\n")
            git("add", "-A")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            git("update-ref", "refs/remotes/origin/main", base)
            git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
            git("mv", "src/old.py", "src/new.py")
            git("rm", "src/delete.py")
            git("update-index", "--chmod=+x", "src/mode.py")
            git("commit", "-qm", "candidate")
            head = git("rev-parse", "HEAD")
            expected = ci.changes(repo, base, head)
            removed = ci.removed_paths(repo, base, head)
            events = ci.preview_change_events(repo, base, head, expected)
            cfg, digest = ci.read_catalog(repo, base, path, "base")
            classification = ci.classification_preview(cfg, expected, base, head, digest,
                nonregular_paths=ci.nonregular_changes(repo, base, head),
                removed_paths=removed,
                executable_paths=ci.preview_executable_paths(repo, base, head, expected),
                change_events=events)
            args = SimpleNamespace(repo_root=repo, base=base, head=head, config_path=path,
                config_source="base", config_ref="", trusted_ref="auto", default_branch="main",
                worktree=False, output=None, preview_scope=None, preview_domain="", preview_lane="",
                source_trust="internal", stage="ready")
            with patch.object(ci, "_diff_name_status_entries", wraps=ci._diff_name_status_entries) as read, \
                    patch.object(ci, "git", wraps=ci.git) as git_calls:
                plan = ci.run_accepted_v2_plan(args)
                self.assertEqual(read.call_count, 1)
                self.assertEqual(sum(call.args[1] == "ls-tree" for call in git_calls.call_args_list), 2)
                ci.run_accepted_v2_plan(args)
                self.assertEqual(sum(call.args[1] == "ls-tree" for call in git_calls.call_args_list), 4)
            self.assertEqual(plan, ci.accepted_v2_plan(cfg, classification,
                "refs/remotes/origin/main", path))
            args.trusted_ref = ""
            with patch.object(ci, "_diff_name_status_entries", wraps=ci._diff_name_status_entries) as read, \
                    patch.object(ci, "git", wraps=ci.git) as git_calls:
                preview = ci.run_classification_preview(args)
                self.assertEqual(read.call_count, 1)
                self.assertEqual(sum(call.args[1] == "ls-tree" for call in git_calls.call_args_list), 2)
                audit = ci.run_classification_preview(args, coverage_audit=True)
                self.assertEqual(read.call_count, 2)
                self.assertEqual(sum(call.args[1] == "ls-tree" for call in git_calls.call_args_list), 4)
                self.assertEqual(ci.run_classification_preview(args, coverage_audit=True), audit)
                self.assertEqual(sum(call.args[1] == "ls-tree" for call in git_calls.call_args_list), 6)
            self.assertEqual(preview["changes"], classification["changes"])
            self.assertIn("src/old.py", removed)
            self.assertIn("src/delete.py", removed)
            self.assertEqual(events["src/new.py"][0]["peer"], "src/old.py")
            self.assertIn("src/mode.py", ci.preview_executable_paths(repo, base, head, expected))

    def test_block_propagation_matches_fixed_point_and_preserves_root_diagnostics(self):
        from itertools import permutations
        lanes = {"a": {"requires": ["b", "c"]}, "b": {"requires": ["d"]},
                 "c": {"requires": ["d"]}, "d": {}, "e": {"requires": ["c"]},
                 "independent": {}}
        for order in permutations(lanes):
            for initial in ({}, {"d": "FORK_UNSAFE"},
                            {"d": "FORK_UNSAFE", "b": "LANE_STAGE_INELIGIBLE"},
                            {"c": "FULL_SCOPE_REQUIRES_EXPLICIT_FULL"}):
                expected = dict(initial)
                changed = True
                while changed:
                    changed = False
                    for lid in order:
                        if lid not in expected and any(dep in expected for dep in lanes[lid].get("requires", [])):
                            expected[lid] = "PREREQUISITE_BLOCKED"
                            changed = True
                actual = dict(initial)
                ci._propagate_blocked_prerequisites(lanes, order, actual)
                self.assertEqual(actual, expected)

    def test_both_modes_materialize_only_accepted_declared_lanes(self):
        import hashlib
        for mode in ("domain", "lightweight"):
            cfg = self.cfg(mode)
            p = self.plan(cfg, ["src/worker.py"])
            self.assertEqual(p["contract"], ci.ACCEPTED_V2_PLAN)
            self.assertEqual(p["plan_status"], "READY_FOR_HOST_REVIEW")
            self.assertEqual(p["selected_lane_ids"], ["lint", "unit", "integration"])
            self.assertEqual(p["selected_lane_ids"], p["retained_lane_ids"])
            self.assertEqual(p["pruned_lane_ids"], [])
            self.assertEqual([x["tier"] for x in p["lane_specs"]], ["V0", "V1", "V2"])
            self.assertEqual([x["command"] for x in p["lane_specs"]], [["echo", x] for x in p["selected_lane_ids"]])
            self.assertTrue(all(x["command_source"] == "ACCEPTED_CATALOG_DECLARATION" for x in p["lane_specs"]))
            self.assertFalse(p["execution_allowed"])
            self.assertFalse(p["static_candidates_executable"])
            self.assertFalse(p["tested_checkout_verified"])
            self.assertFalse(p["host_ref_provenance_verified"])
            self.assertEqual(p["test_status"], "NOT_RUN")
            self.assertTrue(p["review_required"])
            self.assertEqual(p["execution_authority"], "NONE")
            digest = p.pop("plan_sha256")
            self.assertEqual(digest, hashlib.sha256(json.dumps(p, sort_keys=True, separators=(",", ":"),
                                                             ensure_ascii=True).encode("ascii")).hexdigest())

    def test_canonical_plan_digest_is_stable_and_rejects_malformed_evidence(self):
        import hashlib
        p = self.plan(self.cfg(), ["src/worker.py"])
        expected = hashlib.sha256(json.dumps(
            {k: v for k, v in p.items() if k != "plan_sha256"},
            sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")).hexdigest()
        self.assertEqual(ci.accepted_plan_digest(p), expected)
        self.assertTrue(ci.accepted_plan_digest_valid(p))
        self.assertTrue(ci.accepted_plan_digest_valid(dict(reversed(list(p.items())))))
        for invalid in (None, [], {}, dict(p, plan_sha256=None),
                        dict(p, plan_sha256="f"*64), dict(p, stage="release"),
                        dict(p, invalid=float("nan")), dict(p, invalid=object())):
            self.assertFalse(ci.accepted_plan_digest_valid(invalid))
        # Even a digest computed with permissive JSON must not accept NaN.
        malformed = dict(p, invalid=float("nan"))
        malformed["plan_sha256"] = hashlib.sha256(json.dumps(
            {k: v for k, v in malformed.items() if k != "plan_sha256"},
            sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")).hexdigest()
        self.assertFalse(ci.accepted_plan_digest_valid(malformed))

    def test_gaps_block_all_specs_and_no_implicit_full(self):
        cfg = self.cfg()
        invalid = self.cfg()
        invalid["tests"][-1]["paths"] = ["src/**"]
        with self.assertRaisesRegex(ci.RouteError, "V2_FULL_SCOPE_MUST_BE_EXPLICIT"):
            self.plan(invalid, ["src/worker.py"])
        p = self.plan(cfg, ["src/worker.py", "unknown.bin"])
        self.assertEqual(p["plan_status"], "BLOCKED_REVIEW")
        self.assertEqual(p["lane_specs"], [])
        self.assertEqual([x["code"] for x in p["mapping_issues"] if x.get("path") == "unknown.bin"],
                         ["UNRESOLVED_CHANGE"])
        self.assertNotIn("ACCEPTED_PLAN_NO_MATCHED_LANE", [x["code"] for x in p["mapping_issues"]])
        p = self.plan(cfg, ["src/worker.py"], statuses={"src/worker.py": "unknown"})
        self.assertEqual(p["plan_status"], "BLOCKED_REVIEW")
        self.assertEqual(p["lane_specs"], [])
        cfg["tests"] = [cfg["tests"][-1]]
        p = self.plan(cfg, ["src/worker.py"])
        self.assertEqual(p["plan_status"], "BLOCKED_REVIEW")
        self.assertEqual(p["selected_lane_ids"], [])
        cfg["tests"] = []
        p = self.plan(cfg, ["src/worker.py"])
        self.assertEqual(p["plan_status"], "BLOCKED_REVIEW")
        self.assertEqual(p["mapping_issues"], [{"code": "PATH_LEVEL_COVERAGE_MISSING",
            "path": "src/worker.py", "domain": None, "minimum_level": "V1"}])
        self.assertFalse(p["static_candidates_executable"])
        for paths in ([], ["docs/guide.md"]):
            p = self.plan(cfg, paths)
            self.assertEqual(p["plan_status"], "NO_SELECTED_LANES")
            self.assertEqual(p["test_status"], "NOT_RUN")

    def test_stage_prerequisite_and_legacy_isolation(self):
        cfg = self.cfg()
        cfg["tests"][0]["stages"] = ["ready"]
        p = self.plan(cfg, ["src/worker.py"], stage="milestone")
        self.assertEqual(p["plan_status"], "BLOCKED_REVIEW")
        self.assertEqual(p["lane_specs"], [])
        self.assertIn("PREREQUISITE_BLOCKED", [x["code"] for x in p["mapping_issues"]])
        with self.assertRaises(ci.RouteError):
            self.plan(cfg, ["src/worker.py"], stage="release")
        with self.assertRaises(ci.RouteError):
            self.plan(catalog(), ["src/worker.py"])

    def test_accepted_main_scopes_bind_current_catalog_and_independent_comparison(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            def git(*args):
                return subprocess.check_output(["git", "-C", d, *args], text=True).strip()
            git("init", "-q", "-b", "main")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.invalid")
            (repo / ".github").mkdir()
            (repo / "src").mkdir()
            source = repo / "src/worker.py"
            source.write_text("x=1\n")
            # The comparison commit has no V2 catalog. Only the current
            # accepted default ref authorizes the new recipe.
            git("add", "-A")
            git("commit", "-qm", "old")
            before = git("rev-parse", "HEAD")
            cfg = self.cfg("domain")
            cfg["tests"].pop()  # Merloom release has no special full lane
            cfg["tests"][0]["paths"].append(".github/**")
            cfg["tests"][1]["evidence_kind"] = "command"
            cfg["tests"][2]["evidence_kind"] = "command"
            cfg["tests"][2]["stages"] = ["ready", "release"]
            (repo / ".github/ci-capabilities-v2.json").write_text(json.dumps(cfg))
            source.write_text("x=2\n")
            git("add", "-A")
            git("commit", "-qm", "accepted main")
            head = git("rev-parse", "HEAD")
            git("update-ref", "refs/remotes/origin/main", head)
            git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
            def invoke(*flags, mode="accepted-plan", target=head):
                return subprocess.run([sys.executable, str(SCRIPT), mode, "--repo-root", d,
                    "--trusted-ref", "auto", "--head", target, "--accepted-main", *flags],
                    capture_output=True, text=True)
            cases = [
                (["--stage","milestone","--base",before], ["lint","unit"], before, "affected"),
                (["--stage","focused","--focused-test","integration"], ["lint","integration"], head, "focused"),
                (["--stage","release"], ["lint","unit","integration"], head, "full"),
                (["--stage","none"], [], head, "affected"),
            ]
            for flags, expected, comparison, scope in cases:
                proc = invoke(*flags)
                self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
                plan = json.loads(proc.stdout)
                self.assertEqual(plan["selected_lane_ids"], expected)
                self.assertEqual(plan["base"], comparison)
                self.assertEqual(plan["config_ref"], head)
                self.assertEqual(plan["scope"], scope)
                self.assertTrue(plan["accepted_main"])
                self.assertFalse(plan["full_suite_claim"])
                run = invoke(*flags, "--expect-plan-sha256", plan["plan_sha256"],
                    "--runner-label", "ubuntu-latest", "--collect-junit", mode="accepted-run")
                self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
                receipt = json.loads(run.stdout)
                self.assertTrue(ci.validate_accepted_v2_receipt(plan, receipt, ["ubuntu-latest"]))
                self.assertFalse(ci.validate_accepted_v2_receipt(plan, dict(receipt, scope="domain"),
                                                                ["ubuntu-latest"]))
            for flags in (["--stage","milestone"], ["--stage","release","--base",before],
                          ["--stage","none","--focused-test","unit"], ["--stage","focused"],
                          ["--stage","focused","--focused-test","unknown"],
                          ["--stage","release","--source-trust","fork"],
                          ["--stage","release","--reviewed-catalog-sha256","a"*64]):
                self.assertEqual(invoke(*flags).returncode, 2, flags)
            self.assertEqual(invoke("--stage","release",target=before).returncode, 2)

    def test_cli_uses_accepted_default_catalog_and_never_runs_recipes(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            def git(*args):
                return subprocess.check_output(["git", "-C", d, *args], text=True).strip()
            git("init", "-q")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.invalid")
            (repo / ".github").mkdir()
            path = repo / ".github/ci-capabilities-v2.json"
            cfg = self.cfg()
            cfg["tests"][1]["command"] = ["python3", "-c", "open('EXECUTED','w').close()"]
            path.write_text(json.dumps(cfg))
            (repo / "src").mkdir()
            (repo / "src/worker.py").write_text("x=1\n")
            git("add", "-A")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            git("update-ref", "refs/remotes/origin/main", base)
            git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
            (repo / "src/worker.py").write_text("x=2\n")
            git("commit", "-qam", "head")
            head = git("rev-parse", "HEAD")
            def invoke(*flags, mode="accepted-plan"):
                return subprocess.run([sys.executable, str(SCRIPT), mode, "--repo-root", d,
                                       "--head", head, *flags], capture_output=True, text=True)
            path.write_text("dirty invalid JSON")
            proc = invoke("--trusted-ref", "auto")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            p = json.loads(proc.stdout)
            self.assertEqual(p["base"], base)
            self.assertEqual(p["config_ref"], base)
            self.assertEqual(p["head"], head)
            self.assertEqual(p["plan_status"], "READY_FOR_HOST_REVIEW")
            self.assertEqual(p["lane_specs"][1]["command"], cfg["tests"][1]["command"])
            self.assertFalse((repo / "EXECUTED").exists())
            for flags in ([], ["--trusted-ref", "refs/remotes/origin/other"],
                          ["--trusted-ref", "auto", "--base", head],
                          ["--trusted-ref", "auto", "--config-ref", head],
                          ["--trusted-ref", "auto", "--default-branch", "other"],
                          ["--trusted-ref", "auto", "--config-source", "head"],
                          ["--trusted-ref", "auto", "--config-source", "file"],
                          ["--trusted-ref", "auto", "--worktree"],
                          ["--trusted-ref", "auto", "--source-trust", "fork",
                           "--config-path", ".github/ci-capabilities-v2.preview.json"],
                          ["--trusted-ref", "auto", "--stage", "draft"],
                          ["--trusted-ref", "auto", "--output", d+"/out"],
                          ["--trusted-ref", "auto", "--github-output", d+"/out"]):
                self.assertEqual(invoke(*flags).returncode, 2, flags)
            self.assertFalse((repo / "out").exists())
            cfg["tests"][1]["command"] = ["echo", "unaccepted"]
            path.write_text(json.dumps(cfg))
            git("commit", "-qam", "catalog change")
            head = git("rev-parse", "HEAD")
            proc = invoke("--trusted-ref", "auto")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("ACCEPTED_PLAN_CATALOG_CHANGE_REQUIRES_REVIEW", proc.stderr)
            self.assertFalse((repo / "EXECUTED").exists())




class NodeJUnitAdapterTests(unittest.TestCase):
    def adapter(self):
        spec = importlib.util.spec_from_file_location("eg_node_junit", SCRIPT.with_name("ci-node-junit.py"))
        adapter = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(adapter)
        return adapter

    def test_node_native_flat_and_nested_report_reuses_router_counts(self):
        adapter = self.adapter()
        raw = b'<testsuites><testcase name="a" classname="test"/><testsuite name="group" tests="2"><testcase name="a"/><testcase name="b"><skipped type="todo"/></testcase></testsuite><!-- tests 3 --></testsuites>'
        rows = adapter.normalize(raw, "tests/a.test.js")
        rows.update(adapter.normalize(b'<testsuites><testcase name="a"/></testsuites>', "tests/b.test.js"))
        payload, passed = adapter.junit(rows)
        counts, _ = ci._junit_counts(payload.decode())
        self.assertFalse(passed)
        self.assertEqual(counts, {"tests": 4, "passed": 3, "failures": 0, "errors": 0, "skipped": 1})

    def test_node_native_report_rejects_empty_duplicate_and_conflicting_results(self):
        adapter = self.adapter()
        for raw in (b'<testsuites/>',
                    b'<testsuites><testcase name="x"/><testcase name="x"/></testsuites>',
                    b'<testsuites><testcase name="x" failure="oops"/></testsuites>',
                    b'<testsuites><testcase name="x"><failure/><skipped/></testcase></testsuites>',
                    b'<!DOCTYPE testsuites><testsuites><testcase name="a"/></testsuites>'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                adapter.normalize(raw, "tests/a.test.js")

    def test_node_adapter_real_subprocess_when_node22_available(self):
        import shutil
        node = shutil.which("node")
        # Keep portable Python contract tests usable without a Node runtime.
        if not node or not subprocess.check_output([node, "--version"], text=True).startswith("v22."):
            return
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "project"
            root.mkdir()
            def git(*args):
                return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()
            git("init", "-q")
            git("config", "user.name", "fixture")
            git("config", "user.email", "fixture@example.invalid")
            (root / "tests").mkdir()
            (root / "tests/a.test.js").write_text("const {test}=require('node:test'); test('a',()=>{});")
            (root / "tests/b.test.js").write_text("const {test}=require('node:test'); test('a',()=>{});")
            git("add", "-A")
            git("commit", "-qm", "fixture")
            report = Path(d) / "junit.xml"
            proc = subprocess.run([sys.executable, "-I", "-B", str(SCRIPT.with_name("ci-node-junit.py")), "--full"],
                                  cwd=root, env=dict(os.environ, EG_CI_JUNIT_PATH=str(report)),
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            counts, _ = ci._junit_counts(report.read_text())
            self.assertEqual(counts["passed"], 2)
            self.assertEqual(git("status", "--porcelain", "--ignored"), "")

class NodeWorkspaceAdapterTests(unittest.TestCase):
    def adapter(self):
        spec = importlib.util.spec_from_file_location(
            "eg_node_env", SCRIPT.with_name("ci-node-env.py"))
        adapter = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(adapter)
        return adapter

    def test_relocatable_workspace_through_aliased_parent(self):
        adapter = self.adapter()
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            physical = root / "physical"
            physical.mkdir()
            template = physical / "template"
            template.mkdir()
            (template / "pkg").mkdir()
            (template / "link").symlink_to("pkg")
            alias = root / "alias"
            alias.symlink_to(physical, target_is_directory=True)
            adapter.check_relocatable(alias / "template")
            (template / "escape").symlink_to("..")
            with self.assertRaises(ValueError):
                adapter.check_relocatable(alias / "template")

    def test_workspace_copies_do_not_mutate_template_or_each_other(self):
        from unittest.mock import patch
        adapter = self.adapter()
        with tempfile.TemporaryDirectory() as d:
            outer = Path(d)
            root = outer / "project"
            shared = outer / "dependencies"
            root.mkdir()
            shared.mkdir(mode=0o700)
            def git(*args):
                return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()
            git("init", "-q")
            git("config", "user.name", "fixture")
            git("config", "user.email", "fixture@example.invalid")
            (root / ".gitignore").write_text("node_modules/\nscratch.txt\n")
            (root / "packages").mkdir()
            (root / "packages" / "shared").mkdir()
            (root / "packages" / "shared" / "index.js").write_text("module.exports = 1;\n")
            git("add", ".")
            git("commit", "-qm", "fixture")
            template = shared / "template"
            import shutil
            shutil.copytree(root, template)
            (template / "node_modules").mkdir()
            (template / "node_modules" / "shared").symlink_to("../packages/shared")
            (template / "node_modules" / "mutable").write_text("original")
            adapter.check_relocatable(template)
            command = [sys.executable, "-B", "-c",
                       "from pathlib import Path; "
                       "assert Path('node_modules/shared/index.js').is_file(); "
                       "assert Path('node_modules/mutable').read_text() == 'original'; "
                       "assert not Path('scratch.txt').exists(); "
                       "Path('node_modules/mutable').write_text('changed'); "
                       "Path('scratch.txt').write_text('lane only')"]
            with patch.object(adapter, "prepare", return_value=template):
                for _ in range(2):
                    self.assertEqual(adapter.run_command(root, shared, command, dict(os.environ)), 0)
            self.assertEqual((template / "node_modules/mutable").read_text(), "original")
            self.assertEqual(list(shared.iterdir()), [template])
            self.assertEqual(git("status", "--porcelain", "--ignored"), "")
            (template / "node_modules/absolute").symlink_to(root)
            with self.assertRaises(ValueError):
                adapter.check_relocatable(template)

    def test_real_npm_workspace_when_node22_available(self):
        import shutil
        from unittest.mock import patch
        node, npm = shutil.which("node"), shutil.which("npm")
        if not node or not npm or not subprocess.check_output([node, "--version"], text=True).startswith("v22."):
            return
        adapter = self.adapter()
        with tempfile.TemporaryDirectory() as d:
            outer = Path(d)
            root = outer / "project"
            shared = outer / "dependencies"
            root.mkdir()
            shared.mkdir(mode=0o700)
            def git(*args):
                return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()
            git("init", "-q")
            git("config", "user.name", "fixture")
            git("config", "user.email", "fixture@example.invalid")
            (root / "package.json").write_text('{"name":"fixture-root","version":"1.0.0","private":true,"workspaces":["packages/*"]}')
            (root / ".gitignore").write_text("node_modules/\n")
            package = root / "packages/shared"
            package.mkdir(parents=True)
            (package / "package.json").write_text('{"name":"fixture-shared","version":"1.0.0","main":"index.js"}')
            (package / "index.js").write_text("module.exports = 42;\n")
            subprocess.run([npm, "install", "--package-lock-only", "--offline", "--ignore-scripts",
                            "--no-audit", "--no-fund"], cwd=root, check=True, capture_output=True)
            git("add", ".")
            git("commit", "-qm", "fixture")
            actual_run = subprocess.run
            installs = []
            def record(argv, **kwargs):
                if argv[:2] == ["npm", "ci"]:
                    installs.append(argv)
                return actual_run(argv, **kwargs)
            with patch.object(adapter.subprocess, "run", side_effect=record):
                for _ in range(2):
                    self.assertEqual(adapter.run_command(root, shared,
                        [node, "-e", "if(require('fixture-shared')!==42) process.exit(1)"],
                        dict(os.environ)), 0)
            self.assertEqual(len(installs), 1)
            self.assertEqual(git("status", "--porcelain", "--ignored"), "")

class PythonEnvironmentAdapterTests(unittest.TestCase):
    def adapter(self):
        spec = importlib.util.spec_from_file_location(
            "eg_python_env", SCRIPT.with_name("ci-python-env.py"))
        adapter = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(adapter)
        return adapter

    def test_prepare_once_for_identical_requirements_then_discard(self):
        from unittest.mock import patch
        adapter = self.adapter()
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            requirement = root / "requirements.txt"
            requirement.write_text("pytest>=8,<9\n")
            calls = []

            def install(argv, **kwargs):
                calls.append(argv)
                if argv[1:3] == ["-m", "venv"]:
                    python = Path(argv[3]) / "bin/python"
                    python.parent.mkdir(parents=True)
                    python.touch()

            with patch.object(adapter.subprocess, "run", side_effect=install):
                first = adapter.prepare_environment(root, requirement, {})
                second = adapter.prepare_environment(root, requirement, {})
                self.assertEqual(first, second)
                self.assertEqual(len(calls), 2)
                requirement.write_text("pytest>=9,<10\n")
                third = adapter.prepare_environment(root, requirement, {})
                self.assertNotEqual(third, first)
                self.assertEqual(len(calls), 4)
            requirement.write_text("-r elsewhere.txt\n")
            with self.assertRaises(ValueError):
                adapter.prepare_environment(root, requirement, {})
        self.assertFalse(root.exists())

    def test_each_suite_uses_exact_checkout_and_isolated_process(self):
        from unittest.mock import patch
        adapter = self.adapter()
        with tempfile.TemporaryDirectory() as d:
            outer = Path(d)
            root = outer / "project"
            shared = outer / "dependencies"
            root.mkdir()
            shared.mkdir(mode=0o700)
            def git(*args):
                return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()
            git("init", "-q")
            git("config", "user.name", "fixture")
            git("config", "user.email", "fixture@example.invalid")
            (root / "requirements.txt").write_text("pytest\n")
            (root / "runner.py").write_text(
                "import os, pathlib, sys\n"
                "assert sys.argv[2:] == ['--junit']\n"
                "assert not pathlib.Path('scratch.txt').exists()\n"
                "pathlib.Path('scratch.txt').write_text('lane-only')\n"
                "pathlib.Path(os.environ['EG_CI_JUNIT_PATH']).write_text("
                "sys.argv[1] + ':' + os.environ['EG_CI_ACCEPTED_BASE'])\n")
            git("add", ".")
            git("commit", "-qm", "fixture")
            base = git("rev-parse", "HEAD")
            with patch.object(adapter, "prepare_environment", return_value=Path(sys.executable)) as prepare:
                for name in ("first", "second"):
                    folder = outer / name
                    folder.mkdir()
                    report = folder / "junit.xml"
                    self.assertEqual(adapter.run_suite(root, shared, "requirements.txt",
                                                       "runner.py", name, report, base), 0)
                    self.assertEqual(report.read_text(), name + ":" + base)
                    self.assertEqual(git("status", "--porcelain", "--ignored"), "")
                self.assertEqual(prepare.call_count, 2)
                for call in prepare.call_args_list:
                    self.assertNotIn("EG_CI_JUNIT_PATH", call.args[2])
                    self.assertNotIn("PYTHONPATH", call.args[2])
            self.assertEqual(list(shared.iterdir()), [])

    def test_cli_canonicalizes_dependency_root_before_suite(self):
        from unittest.mock import patch
        adapter = self.adapter()
        with tempfile.TemporaryDirectory() as d:
            outer = Path(d).resolve()
            root = outer / "project"
            root.mkdir()
            physical = outer / "physical"
            physical.mkdir()
            shared = physical / "dependencies"
            shared.mkdir(mode=0o700)
            alias = outer / "alias"
            alias.symlink_to(physical, target_is_directory=True)
            report = outer / "report"
            report.mkdir()
            env = {"EG_CI_DEPENDENCY_ROOT": str(alias / "dependencies"),
                   "EG_CI_JUNIT_PATH": str(report / "junit.xml"),
                   "EG_CI_ACCEPTED_BASE": "a"*40}
            argv = ["adapter", "--requirements","requirements.txt",
                    "--script","runner.py","--suite","sample"]
            with patch.object(adapter.Path,"cwd",return_value=root), \
                    patch.object(adapter,"git",side_effect=[str(root),""]), \
                    patch.object(adapter,"run_suite",return_value=0) as run, \
                    patch.dict(os.environ,env), patch.object(sys,"argv",argv):
                self.assertEqual(adapter.main(),0)
            self.assertEqual(run.call_args.args[1],shared.resolve())

    def test_failed_install_is_not_reused(self):
        from unittest.mock import patch
        adapter = self.adapter()
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            requirement = root / "requirements.txt"
            requirement.write_text("pytest\n")
            with patch.object(adapter.subprocess, "run",
                              side_effect=subprocess.CalledProcessError(1, "venv")):
                with self.assertRaises(subprocess.CalledProcessError):
                    adapter.prepare_environment(root, requirement, {})
            self.assertEqual(list(root.iterdir()), [requirement])

class XcodeBatchExecutionTests(unittest.TestCase):
    @staticmethod
    def lane(lid, *classes, **overrides):
        command = [*ci.XCODE_RECIPE_PREFIX, "--project", "App.xcodeproj", "--scheme", "App"]
        for klass in classes:
            command.extend(["--only-testing", "AppTests/" + klass])
        return dict({"id": lid, "tier": "V2", "scope": "affected",
                     "cwd": ".", "setup": [], "requires": [], "runner": ["macos-26"],
                     "command": command, "timeout_minutes": 20}, **overrides)

    def test_only_compatible_adjacent_disjoint_recipes_batch(self):
        a = self.lane("a", "First")
        b = self.lane("b", "Second")
        self.assertEqual(ci._xcode_batch_groups([a, b]), [[a, b]])
        for other in (self.lane("b", "First"),
                      dict(b, requires=["a"]), dict(b, setup=[["true"]]),
                      dict(b, runner=["ubuntu-latest"]), dict(b, timeout_minutes=110),
                      dict(b, command=b["command"][:8] + ["--full"]),
                      dict(b, command=b["command"][:7] + ["Other"] + b["command"][8:])):
            with self.subTest(other=other):
                self.assertEqual(ci._xcode_batch_groups([a, other]), [])
        self.assertEqual(ci._xcode_batch_groups([a, {"command": ["true"]}, b]), [])

    def test_partition_preserves_cases_and_rejects_missing_or_foreign_targets(self):
        a = self.lane("a", "First")
        b = self.lane("b", "Second")
        raw = '<testsuite tests="3"><testcase classname="AppTests/First" name="one"/><testcase classname="AppTests/Second" name="one"/><testcase classname="AppTests/Second" name="two"><skipped/></testcase></testsuite>'
        reports, digest = ci._xcode_partition_reports(raw, [a, b])
        self.assertEqual(reports["a"]["counts"]["passed"], 1)
        self.assertEqual(reports["b"]["counts"]["tests"], 2)
        self.assertEqual(reports["b"]["counts"]["skipped"], 1)
        self.assertNotEqual(reports["a"]["report_sha256"], reports["b"]["report_sha256"])
        self.assertEqual(digest, ci.hashlib.sha256(raw.encode()).hexdigest())
        for invalid in (raw.replace("AppTests/Second", "AppTests/Foreign"),
                        '<testsuite><testcase classname="AppTests/First" name="one"/></testsuite>',
                        raw.replace('tests="3"', 'tests="9"')):
            with self.assertRaises(ci.RouteError):
                ci._xcode_partition_reports(invalid, [a, b])

    def test_one_physical_invocation_produces_distinct_lane_receipts(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        a = self.lane("a", "First")
        b = self.lane("b", "Second")
        plan = {"plan_sha256": "a" * 64, "plan_status": "READY_FOR_HOST_REVIEW",
                "lane_specs": [a, b], "base": "b" * 40, "head": "c" * 40,
                "mode": "lightweight", "stage": "ready", "config_ref": "b" * 40,
                "config_sha256": "d" * 64, "accepted_ref": "refs/remotes/origin/main",
                "selected_lane_ids": ["a", "b"], "retained_lane_ids": ["a", "b"]}
        args = SimpleNamespace(head=plan["head"], expect_plan_sha256=plan["plan_sha256"],
                               runner_label=["macos-26"], source_trust="internal",
                               allow_inert_gitlink=[], collect_junit=True,
                               skip_policy_preview_digest="", skip_policy_condition=[],
                               allow_policy_skips=False, skip_policy_adapter_digest="")
        with tempfile.TemporaryDirectory() as d:
            args.repo_root = Path(d)
            calls = []
            def execute(idx, total, lane, root, capture_output, io_lock, *, setup_env, command_env):
                calls.append(lane["command"])
                Path(command_env["EG_CI_JUNIT_PATH"]).write_text(
                    '<testsuite><testcase classname="AppTests/First" name="one"/>'
                    '<testcase classname="AppTests/Second" name="one"/></testsuite>')
                return {"exit_code": 0, "outcome": "PASS", "duration_ms": 100}
            with patch.object(ci, "run_accepted_v2_plan", return_value=plan), \
                 patch.object(ci, "_verify_accepted_checkout", return_value=Path(d).resolve()), \
                 patch.object(ci, "_xcode_adapter_matches", return_value=True), \
                 patch.object(ci, "_run_single_lane", side_effect=execute):
                receipt, rc = ci.run_accepted_v2(args)
            self.assertEqual(rc, 0)
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][-4:], ["--only-testing", "AppTests/First",
                                             "--only-testing", "AppTests/Second"])
            self.assertTrue(ci.successful_receipt_consistent(plan, receipt))
            rows = receipt["lane_receipts"]
            self.assertEqual(rows[0]["execution_batch"], rows[1]["execution_batch"])
            self.assertEqual(rows[0]["execution_batch"]["duration_ms"], 100)
            self.assertNotEqual(rows[0]["test_report"]["report_sha256"],
                                rows[1]["test_report"]["report_sha256"])
            rows[1].pop("execution_batch")
            self.assertFalse(ci.successful_receipt_consistent(plan, receipt))

class XcodeJUnitAdapterTests(unittest.TestCase):
    def fixture(self):
        spec = importlib.util.spec_from_file_location(
            "eg_xcode_junit", SCRIPT.with_name("ci-xcode-junit.py"))
        adapter = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(adapter)
        case = {"nodeType": "Test Case", "nodeIdentifier": "FooTests/testOne()", "result": "Passed"}
        suite = {"nodeType": "Test Suite", "children": [case]}
        bundle = {"nodeType": "Unit test bundle", "name": "AppTests", "children": [suite]}
        tree = {"devices": [{}], "testPlanConfigurations": [{}],
                "testNodes": [{"nodeType": "Test Plan", "children": [bundle]}]}
        summary = {"devicesAndConfigurations": [{}], "result": "Passed", "passedTests": 1,
                   "failedTests": 0, "skippedTests": 0, "expectedFailures": 0, "totalTestCount": 1}
        return adapter, summary, tree, suite, case

    def test_xcode_report_preserves_observed_case_and_outcome(self):
        import xml.etree.ElementTree as ET
        for result, key, tag in (("Passed", "passedTests", None),
                                 ("Failed", "failedTests", "failure"),
                                 ("Skipped", "skippedTests", "skipped"),
                                 ("Expected Failure", "expectedFailures", "skipped")):
            with self.subTest(result=result):
                adapter, summary, tree, _, case = self.fixture()
                summary["passedTests"] = 0
                summary[key] = 1
                summary["result"] = result
                case["result"] = result
                payload, passed = adapter.convert(summary, tree, ["AppTests/FooTests"])
                xml = ET.fromstring(payload)
                self.assertEqual(xml.get("tests"), "1")
                self.assertEqual(passed, result == "Passed")
                row = xml.find("testcase")
                self.assertEqual(row.get("classname"), "AppTests/FooTests")
                self.assertEqual(row.get("name"), "testOne")
                self.assertEqual([child.tag for child in row], [tag] if tag else [])

    def test_xcode_rejects_missing_duplicate_or_unreconciled_cases(self):
        for kind in ("empty", "duplicate", "count", "unknown", "nested",
                     "destination", "unexpected", "missing_class", "expected_count", "summary"):
            with self.subTest(kind=kind):
                adapter, summary, tree, suite, case = self.fixture()
                selections = ["AppTests/FooTests"]
                if kind == "empty":
                    suite["children"] = []
                elif kind == "duplicate":
                    suite["children"].append(dict(case))
                elif kind == "count":
                    summary["totalTestCount"] = 2
                elif kind == "unknown":
                    case["result"] = "unknown"
                elif kind == "nested":
                    case["children"] = [{"nodeType": "Test Case Run", "result": "Failed"}]
                elif kind == "destination":
                    tree["devices"].append({})
                elif kind == "unexpected":
                    selections = ["AppTests/OtherTests"]
                elif kind == "missing_class":
                    selections.append("AppTests/OtherTests")
                elif kind == "expected_count":
                    summary["expectedFailures"] = 1
                elif kind == "summary":
                    summary["result"] = "Failed"
                with self.assertRaises(ValueError):
                    adapter.convert(summary, tree, selections)

class V2HostedExecutionTests(unittest.TestCase):
    def fixture(self, root, mode, catalog_change=False, fork_safe=None, hosted_runner="ubuntu-latest", private_mac=False, vwl_gitlink=False, catalog_split=False, candidate_unmapped=False, candidate_v3=False):
        project = root / "project"
        governance = root / "governance"
        project.mkdir()
        governance.mkdir()

        def git(repo, *args):
            return subprocess.check_output(
                ["git", "-C", str(repo), *args], stderr=subprocess.PIPE, text=True).strip()

        for repo in (project, governance):
            git(repo, "init", "-q", "-b", "main")
            git(repo, "config", "user.name", "test")
            git(repo, "config", "user.email", "test@example.invalid")
        control = governance / "skills/ci-governance/scripts"
        control.mkdir(parents=True)
        for name in ("ci-router.py", "ci-host-v2.py"):
            (control / name).write_bytes(SCRIPT.with_name(name).read_bytes())
        git(governance, "add", "-A")
        git(governance, "commit", "-qm", "trusted governance")
        pin = git(governance, "rev-parse", "HEAD")
        (project / ".github").mkdir()
        (project / "src").mkdir()
        cfg = AcceptedPlanTests.cfg(mode)
        for lane in cfg["tests"][1:]:
            xml = '<testsuite tests="1"><testcase name="' + lane["id"] + '"/></testsuite>'
            lane["command"] = [sys.executable, "-c",
                "import os; from pathlib import Path; "
                "assert 'GH_TOKEN' not in os.environ and 'GITHUB_OUTPUT' not in os.environ; "
                "Path(os.environ['EG_CI_JUNIT_PATH']).write_text(" + repr(xml) + ")"]
        for lane in cfg["tests"]:
            lane["runner"] = (["self-hosted", "macOS", "ARM64", "macmini-shared"]
                              if private_mac else [hosted_runner])
        if fork_safe is not None:
            for lane in cfg["tests"]:
                lane["fork_safe"] = fork_safe
            cfg["tests"][1]["command"] = [sys.executable, "-c",
                "from pathlib import Path; Path(" + repr(str(root / "fork-ran")) + ").touch()"]
        catalog_path = project / ".github/ci-capabilities-v2.json"
        if catalog_split:
            cfg = {"contract": "EG_CI_CAPABILITIES_V2", "mode": "lightweight",
                   "adapter": "python-unittest", "tests": [
                       {"id": "old-suite", "tier": "V1", "scope": "affected",
                        "paths": ["tests/**", ".github/**"], "runner": [hosted_runner],
                        "command": ["true"]}]}
            (project / "tests").mkdir()
            (project / "tests/test_old.py").write_text("def test_old(): pass\n")
        elif catalog_change:
            cfg = {"contract": "EG_CI_CAPABILITIES_V2", "mode": "lightweight",
                   "adapter": "python-unittest", "tests": [
                       dict(cfg["tests"][1], id="unit", tier="V2", scope="affected",
                            paths=["src/**", ".github/**"], requires=[])]}
        if catalog_change and vwl_gitlink:
            cfg["tests"][0]["paths"].append(".gitmodules")
            cfg["classification"] = {"DEPENDENCY": [".gitmodules"]}
        catalog_path.write_text(json.dumps(cfg))
        (project / "src/worker.py").write_text("x=1\n")
        if vwl_gitlink:
            (project / ".gitmodules").write_text('[submodule "third_party/voxcpm"]\n\tpath = third_party/voxcpm\n\turl = https://example.invalid/voxcpm.git\n')
        git(project, "add", "-A")
        if vwl_gitlink:
            git(project, "update-index", "--add", "--cacheinfo",
                "160000,cce58a5b59303c9bd63d12f23afe6a49a4a80c59,third_party/voxcpm")
            # An uninitialized checkout has an empty directory; without it,
            # git commit -a would record a deletion instead of an inert gitlink.
            (project / "third_party/voxcpm").mkdir(parents=True)
        git(project, "commit", "-qm", "accepted")
        base = git(project, "rev-parse", "HEAD")
        git(project, "update-ref", "refs/remotes/origin/main", base)
        git(project, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        git(project, "checkout", "-qb", "feature")
        (project / "src/worker.py").write_text("x=2\n")
        if catalog_split:
            proposed = {"contract": "EG_CI_CAPABILITIES_V2", "mode": "lightweight",
                        "adapter": "python-unittest", "tests": []}
            for lane_id, tier, pattern in (("unit", "V3" if candidate_v3 else "V1", "test_unit.py"),
                                            ("integration", "V3" if candidate_v3 else "V2", "test_integration.py")):
                xml = '<testsuite tests="1"><testcase name="' + lane_id + '"/></testsuite>'
                proposed["tests"].append({"id": lane_id, "tier": tier, "scope": "affected",
                    "paths": ["tests/" + pattern, "tests/test_old.py", ".github/**", "src/**"], "runner": [hosted_runner],
                    "command": [sys.executable, "-c", "import os; from pathlib import Path; "
                        "assert 'GH_TOKEN' not in os.environ and 'GITHUB_OUTPUT' not in os.environ; "
                        "Path(os.environ['EG_CI_JUNIT_PATH']).write_text(" + repr(xml) + ")"]})
            catalog_path.write_text(json.dumps(proposed))
            (project / "tests/test_old.py").unlink()
            (project / "tests/test_unit.py").write_text("def test_unit(): pass\n")
            (project / "tests/test_integration.py").write_text("def test_integration(): pass\n")
            if candidate_unmapped:
                (project / "unmapped").mkdir()
                (project / "unmapped/rogue.bin").write_text("unknown\n")
        elif catalog_change:
            proposed = json.loads(catalog_path.read_text())
            proposed["tests"][0]["command"] = [sys.executable, "-c",
                "import os; from pathlib import Path; Path(" + repr(str(root / "proposed-ran")) + ").touch(); "
                "Path(os.environ['EG_CI_JUNIT_PATH']).write_text(" + repr(
                    '<testsuite tests="1"><testcase name="candidate"/></testsuite>') + ")"]
            catalog_path.write_text(json.dumps(proposed))
        git(project, "add", "-A")
        git(project, "commit", "-qam", "candidate")
        head = git(project, "rev-parse", "HEAD")
        git(project, "checkout", "-q", "main")
        git(project, "merge", "--no-ff", "-qm", "tested merge", "feature")
        tested = git(project, "rev-parse", "HEAD")
        repo = "example/project"
        workflow = "Lost0rz-Lab/Engineering-Governance/.github/workflows/ci-v2-reusable.yml"
        env = dict(os.environ, GITHUB_EVENT_NAME="pull_request", RUNNER_ENVIRONMENT="github-hosted",
                   RUNNER_OS="macOS" if hosted_runner == "macos-26" else "Linux",
                   RUNNER_ARCH="ARM64" if hosted_runner == "macos-26" else "X64",
                   EG_HOSTED_RUNNER=hosted_runner, GITHUB_REPOSITORY=repo, EG_HEAD_REPO=repo, EG_BASE_REPO=repo,
                   EG_PR_DRAFT="false", EG_DEFAULT_BRANCH="main", EG_BASE_REF="main",
                   EG_BASE_SHA=base, EG_HEAD_SHA=head, GITHUB_SHA=tested, EG_ROUTER_SHA=pin,
                   EG_WORKFLOW_REPO="Lost0rz-Lab/Engineering-Governance",
                   EG_WORKFLOW_PATH=".github/workflows/ci-v2-reusable.yml",
                   EG_WORKFLOW_REF=workflow + "@" + pin, GITHUB_RUN_ID="123",
                   GITHUB_RUN_ATTEMPT="1", GH_TOKEN="synthetic", GITHUB_OUTPUT="synthetic",
                   EG_V2_CATALOG_REVIEW="")
        if private_mac:
            path = ".github/workflows/ci-v2-private-macos.yml"
            repo = "Lost0rz-Lab/LibreTV"
            env.update(RUNNER_ENVIRONMENT="self-hosted", RUNNER_OS="macOS", RUNNER_ARCH="ARM64",
                       GITHUB_REPOSITORY=repo, EG_HEAD_REPO=repo, EG_BASE_REPO=repo,
                       GITHUB_REPOSITORY_ID="1187867245", EG_HEAD_REPO_ID="1187867245",
                       EG_REPO_PRIVATE="true", GITHUB_ACTOR_ID="123608299", GITHUB_ACTOR="Lost0rz",
                       GITHUB_TRIGGERING_ACTOR="Lost0rz", EG_WORKFLOW_PATH=path,
                       EG_WORKFLOW_REF="Lost0rz-Lab/Engineering-Governance/" + path + "@" + pin)
        cmd = [sys.executable, "-I", "-B", str(control / "ci-host-v2.py"),
               "--project", str(project), "--governance", str(governance)]
        def invoke(**overrides):
            return subprocess.run(cmd, env=dict(env, **overrides), capture_output=True, text=True)
        invoke.review = base + ":" + head + ":" + ci.hashlib.sha256(catalog_path.read_bytes()).hexdigest()
        return invoke, project, governance, git

    def test_hosted_v2_executes_accepted_recipes_in_both_modes(self):
        for mode in ("domain", "lightweight"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as d:
                invoke, project, governance, git = self.fixture(Path(d), mode)
                proc = invoke()
                self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
                result = json.loads(proc.stdout)
                self.assertEqual(result["contract"], "EG_CI_HOSTED_EXECUTION_V2")
                self.assertEqual(result["execution_status"], "COMMANDS_REPORTED")
                self.assertTrue(result["receipt_consistent"])
                self.assertTrue(result["governance_postcheck"])
                self.assertEqual(result["command_receipt"]["mode"], mode)
                self.assertEqual(result["command_receipt"]["reported_test_status"],
                                 "ALL_TEST_LANES_REPORT_NONEMPTY_PASS")
                self.assertEqual(result["catalog_review_source"], "NONE")
                self.assertEqual(result["command_receipt"]["config_ref"], result["host_context"]["config_ref"])
                self.assertNotIn("candidate_catalog_execution", result["command_receipt"])
                router = governance / "skills/ci-governance/scripts/ci-router.py"
                base, head = git(project, "rev-parse", "HEAD^1"), git(project, "rev-parse", "HEAD")
                plan = subprocess.run([sys.executable, "-I", "-B", str(router), "accepted-plan",
                    "--repo-root", str(project), "--trusted-ref", "auto", "--default-branch", "main",
                    "--base", base, "--head", head, "--stage", "ready",
                    "--config-path", ".github/ci-capabilities-v2.json"], capture_output=True, text=True)
                self.assertEqual(plan.returncode, 0, plan.stderr)
                normal_plan = json.loads(plan.stdout)
                self.assertEqual(normal_plan["config_ref"], base)
                self.assertTrue(all(lane["command_source"] == "ACCEPTED_CATALOG_DECLARATION"
                                    for lane in normal_plan["lane_specs"]))
                self.assertEqual(result["merge_readiness"], "UNVERIFIED")
                self.assertFalse(result["independent_provenance_verified"])

    def test_hosted_internal_ready_executes_ephemeral_candidate_catalog_for_test_split(self):
        with tempfile.TemporaryDirectory() as d:
            invoke, project, governance, git = self.fixture(Path(d), "lightweight", catalog_split=True)
            proc = invoke()
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            result = json.loads(proc.stdout)
            self.assertEqual(result["catalog_review_source"], "HOSTED_INTERNAL_CANDIDATE")
            self.assertEqual(result["command_receipt"]["selected_lane_ids"], ["unit", "integration"])
            self.assertEqual(result["command_receipt"]["candidate_catalog_execution"]["command_source"],
                             "HOSTED_INTERNAL_CANDIDATE_CATALOG")
            control = governance / "skills/ci-governance/scripts/ci-router.py"
            spec = importlib.util.spec_from_file_location("candidate_receipt_router", control)
            router = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(router)
            tested = git(project, "rev-parse", "HEAD")
            base = git(project, "rev-parse", "HEAD^1")
            plan_proc = subprocess.run([sys.executable, "-I", "-B", str(control), "accepted-plan",
                "--repo-root", str(project), "--trusted-ref", "auto", "--default-branch", "main",
                "--base", base, "--head", tested, "--stage", "ready",
                "--config-path", ".github/ci-capabilities-v2.json", "--allow-hosted-candidate-catalog"],
                capture_output=True, text=True)
            self.assertEqual(plan_proc.returncode, 0, plan_proc.stderr)
            plan = json.loads(plan_proc.stdout)
            self.assertEqual(plan["plan_sha256"], result["command_receipt"]["plan_sha256"])
            self.assertTrue(all(lane["command_source"] == "HOSTED_INTERNAL_CANDIDATE_CATALOG"
                                for lane in plan["lane_specs"]))
            self.assertTrue(router.validate_accepted_v2_receipt(
                plan, result["command_receipt"], ["ubuntu-latest"], allow_hosted_candidate_catalog=True))
            self.assertFalse(router.validate_accepted_v2_receipt(
                plan, result["command_receipt"], ["ubuntu-latest"]))

    def test_fork_catalog_change_stays_plan_only_on_accepted_base(self):
        with tempfile.TemporaryDirectory() as d:
            invoke, _, _, _ = self.fixture(Path(d), "lightweight", catalog_change=True, fork_safe=True)
            proc = invoke(EG_HEAD_REPO="fork/project")
            self.assertEqual(proc.returncode, 3, proc.stderr + proc.stdout)
            result = json.loads(proc.stdout)
            self.assertEqual(result["execution_status"], "FORK_PLAN_ONLY")
            self.assertEqual(result["plan"]["config_ref"], result["host_context"]["config_ref"])
            self.assertEqual(result["plan"]["plan_status"], "BLOCKED_REVIEW")
            self.assertEqual(result["plan"]["lane_specs"], [])
            self.assertIn({"code": "FORK_CATALOG_CHANGE_REQUIRES_REVIEW",
                           "path": ".github/ci-capabilities-v2.json"}, result["plan"]["mapping_issues"])
            self.assertNotIn("candidate_catalog_execution", result["plan"])
            self.assertFalse((Path(d) / "proposed-ran").exists())

    def test_private_mac_catalog_change_without_review_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            invoke, _, _, _ = self.fixture(Path(d), "lightweight", catalog_change=True, private_mac=True)
            proc = invoke()
            self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
            self.assertIn("ACCEPTED_PLAN_CATALOG_CHANGE_REQUIRES_REVIEW", proc.stderr)
            self.assertFalse((Path(d) / "proposed-ran").exists())

    def test_candidate_cli_rejects_self_hosted_runner_labels(self):
        with tempfile.TemporaryDirectory() as d:
            _, project, governance, git = self.fixture(Path(d), "lightweight", catalog_split=True)
            router = governance / "skills/ci-governance/scripts/ci-router.py"
            base = git(project, "rev-parse", "HEAD^1")
            head = git(project, "rev-parse", "HEAD")
            common = ["--repo-root", str(project), "--trusted-ref", "auto", "--default-branch", "main",
                      "--base", base, "--head", head, "--stage", "ready",
                      "--config-path", ".github/ci-capabilities-v2.json", "--allow-hosted-candidate-catalog"]
            plan_proc = subprocess.run([sys.executable, "-I", "-B", str(router), "accepted-plan", *common],
                                       capture_output=True, text=True)
            self.assertEqual(plan_proc.returncode, 0, plan_proc.stderr)
            plan = json.loads(plan_proc.stdout)
            run = subprocess.run([sys.executable, "-I", "-B", str(router), "accepted-run", *common,
                "--expect-plan-sha256", plan["plan_sha256"], "--runner-label", "self-hosted", "--collect-junit"],
                capture_output=True, text=True)
            self.assertEqual(run.returncode, 2)
            self.assertIn("HOSTED_CANDIDATE_CATALOG_REQUIRES_HOSTED_RUNNER", run.stderr)

    def test_hosted_candidate_inventory_rejects_unmapped_or_milestone_gap(self):
        for options in ({"candidate_unmapped": True}, {"candidate_v3": True}):
            with self.subTest(options=options), tempfile.TemporaryDirectory() as d:
                _, project, governance, git = self.fixture(
                    Path(d), "lightweight", catalog_split=True, **options)
                router = governance / "skills/ci-governance/scripts/ci-router.py"
                base = git(project, "rev-parse", "HEAD^1")
                head = git(project, "rev-parse", "HEAD")
                proc = subprocess.run([sys.executable, "-I", "-B", str(router), "accepted-plan",
                    "--repo-root", str(project), "--trusted-ref", "auto", "--default-branch", "main",
                    "--base", base, "--head", head, "--stage", "ready",
                    "--config-path", ".github/ci-capabilities-v2.json",
                    "--allow-hosted-candidate-catalog"], capture_output=True, text=True)
                self.assertEqual(proc.returncode, 2)
                self.assertIn("V2_CATALOG_REVIEW_INVENTORY_BLOCKED", proc.stderr)
                self.assertIn("milestone_mapping_issues", proc.stderr)

    def test_hosted_macos_declared_platform_binds_receipt_and_rejects_mismatch(self):
        # Linux contract simulation: this is not a native macOS acceptance run.
        with tempfile.TemporaryDirectory() as d:
            invoke, _, _, _ = self.fixture(Path(d), "lightweight", hosted_runner="macos-26")
            proc = invoke()
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            result = json.loads(proc.stdout)
            self.assertEqual(result["host_context"]["runner_labels"], ["macos-26"])
            self.assertEqual(result["command_receipt"]["runner_labels"], ["macos-26"])
            self.assertTrue(result["receipt_consistent"])
            for overrides in ({"RUNNER_ARCH": "X64"}, {"RUNNER_ENVIRONMENT": "self-hosted"},
                              {"EG_HOSTED_RUNNER": "ubuntu-latest", "RUNNER_OS": "Linux"},
                              {"EG_HOSTED_RUNNER": "macmini-shared"}):
                with self.subTest(overrides=overrides):
                    denied = invoke(**overrides)
                    self.assertEqual(denied.returncode, 2, denied.stderr + denied.stdout)
                    self.assertFalse(denied.stdout)
            fork = invoke(EG_HEAD_REPO="fork/project")
            self.assertEqual(fork.returncode, 3, fork.stderr + fork.stdout)
            self.assertFalse(json.loads(fork.stdout)["execution_allowed"])

    def test_private_mac_profile_uses_same_receipt_and_denies_untrusted_context(self):
        # Contract simulation only; runner-group and native host are external facts.
        with tempfile.TemporaryDirectory() as d:
            invoke, _, _, _ = self.fixture(Path(d), "lightweight", private_mac=True)
            proc = invoke()
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            result = json.loads(proc.stdout)
            self.assertEqual(result["contract"], "EG_CI_PRIVATE_MAC_EXECUTION_V2")
            self.assertEqual(result["host_context"]["execution_profile"], "PRIVATE_MAC")
            self.assertEqual(result["command_receipt"]["runner_labels"],
                             sorted(["self-hosted", "macOS", "ARM64", "macmini-shared"]))
            self.assertTrue(result["receipt_consistent"])
            for overrides in (
                {"EG_REPO_PRIVATE": "false"}, {"GITHUB_REPOSITORY_ID": "0"},
                {"EG_HEAD_REPO": "fork/project"}, {"EG_HEAD_REPO_ID": "0"},
                {"GITHUB_ACTOR_ID": "0"}, {"GITHUB_TRIGGERING_ACTOR": "other"},
                {"RUNNER_ARCH": "X64"}, {"RUNNER_ENVIRONMENT": "github-hosted"},
                {"EG_WORKFLOW_PATH": ".github/workflows/ci-v2-reusable.yml"},
                {"GITHUB_EVENT_NAME": "pull_request_target"}, {"EG_PR_DRAFT": "true"},
            ):
                with self.subTest(overrides=overrides):
                    denied = invoke(**overrides)
                    self.assertEqual(denied.returncode, 2, denied.stderr + denied.stdout)
                    self.assertFalse(denied.stdout)

    def test_merloom_private_main_events_use_same_accepted_receipts(self):
        with tempfile.TemporaryDirectory() as d:
            invoke, project, _, git = self.fixture(Path(d), "domain", private_mac=True)
            head = git(project, "rev-parse", "HEAD")
            base = git(project, "rev-parse", "HEAD^1")
            git(project, "update-ref", "refs/remotes/origin/main", head)
            repo = "Lost0rz-Lab/Merloom"
            env = dict(GITHUB_REPOSITORY=repo, GITHUB_REPOSITORY_ID="1252486184",
                       EG_HEAD_REPO=repo, EG_HEAD_REPO_ID="1252486184", EG_BASE_REPO="",
                       GITHUB_REF="refs/heads/main", EG_BASE_SHA="", EG_HEAD_SHA="",
                       EG_EVENT_BEFORE=base)
            for event, stage, extra, expected in (
                ("push","auto",{},["lint","unit","integration"]),
                ("workflow_dispatch","ready",{"EG_COMPARISON_BASE":base},["lint","unit","integration"]),
                ("workflow_dispatch","focused",{"EG_FOCUSED_TEST":"unit"},["lint","unit"]),
                ("workflow_dispatch","milestone",{"EG_COMPARISON_BASE":base},["lint","unit","integration"]),
                ("workflow_dispatch","release",{},["full"]),
                ("workflow_dispatch","none",{},[]),
            ):
                proc = invoke(**dict(env, GITHUB_EVENT_NAME=event, EG_STAGE=stage, **extra))
                self.assertEqual(proc.returncode,0,proc.stderr + proc.stdout)
                result = json.loads(proc.stdout)
                self.assertTrue(result["receipt_consistent"])
                self.assertEqual(result["host_context"]["config_ref"],head)
                self.assertEqual(result["command_receipt"]["selected_lane_ids"],expected)
                self.assertTrue(result["command_receipt"]["accepted_main"])
            for overrides in (
                {"GITHUB_REF":"refs/heads/feature"},
                {"EG_STAGE":"ready"},
                {"EG_EVENT_BEFORE":"0"*40},
                {"GITHUB_REPOSITORY":"Lost0rz-Lab/LibreTV", "GITHUB_REPOSITORY_ID":"1187867245",
                 "EG_HEAD_REPO":"Lost0rz-Lab/LibreTV","EG_HEAD_REPO_ID":"1187867245"},
                {"GITHUB_EVENT_NAME":"workflow_dispatch","EG_STAGE":"focused"},
                {"GITHUB_EVENT_NAME":"workflow_dispatch","EG_STAGE":"none","EG_COMPARISON_BASE":base},
            ):
                proc=invoke(**dict(env,GITHUB_EVENT_NAME="push",EG_STAGE="auto") | overrides)
                self.assertEqual(proc.returncode,2,proc.stderr+proc.stdout)
            git(project,"update-ref","refs/remotes/origin/main",base)
            proc=invoke(**dict(env,GITHUB_EVENT_NAME="push",EG_STAGE="auto"))
            self.assertEqual(proc.returncode,2,proc.stderr+proc.stdout)

    def test_vwl_private_profile_preserves_inert_gitlink_and_manual_scope(self):
        with tempfile.TemporaryDirectory() as d:
            invoke, project, _, git = self.fixture(Path(d), "domain", private_mac=True, vwl_gitlink=True)
            repo = "Lost0rz-Lab/VideoWorkflowLab"
            env = dict(GITHUB_REPOSITORY=repo, GITHUB_REPOSITORY_ID="1456302039",
                       EG_HEAD_REPO=repo, EG_HEAD_REPO_ID="1456302039", EG_BASE_REPO=repo)
            result = invoke(**env)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            receipt = json.loads(result.stdout)
            self.assertTrue(receipt["receipt_consistent"])
            self.assertEqual(receipt["command_receipt"]["host_declared_inert_gitlinks"],
                             {"third_party/voxcpm": "cce58a5b59303c9bd63d12f23afe6a49a4a80c59"})
            tested = git(project, "rev-parse", "HEAD")
            base = git(project, "rev-parse", "HEAD^1")
            git(project, "update-ref", "refs/remotes/origin/main", tested)
            main = dict(env, GITHUB_REF="refs/heads/main", GITHUB_EVENT_NAME="workflow_dispatch",
                        EG_STAGE="focused", EG_FOCUSED_TEST="unit")
            result = invoke(**main)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            self.assertEqual(json.loads(result.stdout)["command_receipt"]["selected_lane_ids"], ["lint", "unit"])
            push = invoke(**dict(env, GITHUB_REF="refs/heads/main", GITHUB_EVENT_NAME="push",
                                 EG_STAGE="auto", EG_EVENT_BEFORE=base))
            self.assertEqual(push.returncode, 2, push.stderr + push.stdout)
            checkout = project / "third_party/voxcpm"
            checkout.mkdir(parents=True, exist_ok=True)
            (checkout / "unexpected").write_text("not inert")
            denied = invoke(**main)
            self.assertNotEqual(denied.returncode, 0, denied.stderr + denied.stdout)

    def test_gift_private_admission_and_manual_scope_no_push(self):
        with tempfile.TemporaryDirectory() as d:
            invoke, project, _, git = self.fixture(Path(d), "lightweight", private_mac=True)
            repo = "Lost0rz-Lab/gift"
            env = dict(GITHUB_REPOSITORY=repo, GITHUB_REPOSITORY_ID="1308247585",
                       EG_HEAD_REPO=repo, EG_HEAD_REPO_ID="1308247585", EG_BASE_REPO=repo)
            result = invoke(**env)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            self.assertTrue(json.loads(result.stdout)["receipt_consistent"])
            tested = git(project, "rev-parse", "HEAD")
            base = git(project, "rev-parse", "HEAD^1")
            git(project, "update-ref", "refs/remotes/origin/main", tested)
            main = dict(env, GITHUB_REF="refs/heads/main", GITHUB_EVENT_NAME="workflow_dispatch",
                        EG_STAGE="none")
            result = invoke(**main)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            self.assertTrue(json.loads(result.stdout)["receipt_consistent"])
            for override in (
                {"GITHUB_REPOSITORY_ID": "1"},
                {"EG_HEAD_REPO_ID": "1"},
                {"EG_REPO_PRIVATE": "false"},
                {"GITHUB_REF": "refs/heads/feature"},
                {"GITHUB_EVENT_NAME": "push", "EG_STAGE": "auto", "EG_EVENT_BEFORE": base},
            ):
                proc = invoke(**dict(main, **override))
                self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)

    def test_libretv_private_admission_and_manual_scope_no_push(self):
        with tempfile.TemporaryDirectory() as d:
            invoke, project, _, git = self.fixture(Path(d), "lightweight", private_mac=True)
            repo = "Lost0rz-Lab/LibreTV"
            env = dict(GITHUB_REPOSITORY=repo, GITHUB_REPOSITORY_ID="1187867245",
                       EG_HEAD_REPO=repo, EG_HEAD_REPO_ID="1187867245", EG_BASE_REPO=repo)
            result = invoke(**env)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            self.assertTrue(json.loads(result.stdout)["receipt_consistent"])
            tested = git(project, "rev-parse", "HEAD")
            base = git(project, "rev-parse", "HEAD^1")
            git(project, "update-ref", "refs/remotes/origin/main", tested)
            main = dict(env, GITHUB_REF="refs/heads/main", GITHUB_EVENT_NAME="workflow_dispatch",
                        EG_STAGE="none")
            result = invoke(**main)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            self.assertTrue(json.loads(result.stdout)["receipt_consistent"])
            for override in (
                {"GITHUB_REPOSITORY_ID": "1"},
                {"EG_HEAD_REPO_ID": "1"},
                {"EG_REPO_PRIVATE": "false"},
                {"GITHUB_REF": "refs/heads/feature"},
                {"GITHUB_EVENT_NAME": "push", "EG_STAGE": "auto", "EG_EVENT_BEFORE": base},
            ):
                proc = invoke(**dict(main, **override))
                self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)

    def test_vwl_catalog_review_preserves_verified_inert_gitlink(self):
        with tempfile.TemporaryDirectory() as d:
            invoke, project, _, _ = self.fixture(Path(d), "lightweight", catalog_change=True,
                                                private_mac=True, vwl_gitlink=True)
            env = dict(GITHUB_REPOSITORY="Lost0rz-Lab/VideoWorkflowLab", GITHUB_REPOSITORY_ID="1456302039",
                       EG_HEAD_REPO="Lost0rz-Lab/VideoWorkflowLab", EG_HEAD_REPO_ID="1456302039",
                       EG_BASE_REPO="Lost0rz-Lab/VideoWorkflowLab", EG_V2_CATALOG_REVIEW=invoke.review)
            denied = invoke(EG_V2_CATALOG_REVIEW=invoke.review)
            self.assertNotEqual(denied.returncode, 0, denied.stderr + denied.stdout)
            proc = invoke(**env)
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            result = json.loads(proc.stdout)
            self.assertTrue(result["receipt_consistent"])
            self.assertEqual(result["command_receipt"]["host_declared_inert_gitlinks"],
                             {"third_party/voxcpm": "cce58a5b59303c9bd63d12f23afe6a49a4a80c59"})
            self.assertFalse((Path(d) / "proposed-ran").exists())
            (project / "third_party/voxcpm/unexpected").write_text("not inert")
            denied = invoke(**env)
            self.assertNotEqual(denied.returncode, 0, denied.stderr + denied.stdout)

    def test_hosted_catalog_review_binds_base_head_and_digest(self):
        with tempfile.TemporaryDirectory() as d:
            invoke, _, _, _ = self.fixture(Path(d), "lightweight", catalog_change=True)
            proposed = Path(d) / "proposed-ran"
            base, head, digest = invoke.review.split(":")
            proc = invoke()
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            result = json.loads(proc.stdout)
            self.assertEqual(result["catalog_review_source"], "HOSTED_INTERNAL_CANDIDATE")
            self.assertEqual(result["command_receipt"]["candidate_catalog_execution"]["candidate_config_sha256"], digest)
            self.assertTrue(proposed.exists())
            proposed.unlink()
            for declaration in ("invalid", base + ":" + head + ":" + "0"*64):
                with self.subTest(declaration=declaration):
                    proc = invoke(EG_V2_CATALOG_REVIEW=declaration)
                    self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
                    self.assertFalse(proc.stdout)
                    self.assertFalse(proposed.exists())
            for stale in ("0"*40 + ":" + head + ":" + digest,
                          base + ":" + "0"*40 + ":" + digest):
                proc = invoke(EG_V2_CATALOG_REVIEW=stale)
                self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
                self.assertEqual(json.loads(proc.stdout)["catalog_review_source"], "HOSTED_INTERNAL_CANDIDATE")
                self.assertTrue(proposed.exists())
                proposed.unlink()
            proc = invoke(EG_V2_CATALOG_REVIEW=invoke.review)
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            result = json.loads(proc.stdout)
            self.assertTrue(result["receipt_consistent"])
            self.assertEqual(result["catalog_review_source"], "HOSTED_INTERNAL_CANDIDATE")
            self.assertEqual(result["command_receipt"]["candidate_catalog_execution"]["candidate_config_sha256"], digest)
            self.assertTrue(proposed.exists())
            proposed.unlink()
            self.assertEqual(result["merge_readiness"], "UNVERIFIED")
            # A retirement declaration is separately typed and must not turn
            # an ordinary catalog review into an executable retirement plan.
            for suffix in (":other:" + "a"*40 + ":1:1:1:" + "b"*64,
                           ":retirement:" + "a"*40 + ":1:1:1:" + "b"*64):
                proc = invoke(EG_V2_CATALOG_REVIEW=invoke.review + suffix)
                self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
                self.assertFalse(proc.stdout)
                self.assertFalse(proposed.exists())

    def test_hosted_fork_reports_plan_without_candidate_execution_or_ready(self):
        for mode in ("domain", "lightweight"):
            for safe in (True, False):
                with self.subTest(mode=mode, safe=safe), tempfile.TemporaryDirectory() as d:
                    invoke, _, _, _ = self.fixture(Path(d), mode, fork_safe=safe)
                    proc = invoke(EG_HEAD_REPO="fork/project",
                                  EG_V2_CATALOG_REVIEW="invalid ignored for fork")
                    self.assertEqual(proc.returncode, 3, proc.stderr + proc.stdout)
                    result = json.loads(proc.stdout)
                    self.assertEqual(result["contract"], "EG_CI_HOSTED_FORK_PLAN_V2")
                    self.assertEqual(result["host_context"]["source_trust"], "fork")
                    self.assertEqual(result["execution_status"], "FORK_PLAN_ONLY")
                    self.assertFalse(result["execution_allowed"])
                    self.assertIsNone(result["command_receipt"])
                    self.assertEqual(result["merge_readiness"], "UNVERIFIED")
                    self.assertEqual(result["plan"]["plan_status"],
                                     "READY_FOR_HOST_REVIEW" if safe else "BLOCKED_REVIEW")
                    self.assertFalse((Path(d) / "fork-ran").exists())
        with tempfile.TemporaryDirectory() as d:
            invoke, _, _, _ = self.fixture(Path(d), "lightweight", catalog_change=True)
            proc = invoke(EG_HEAD_REPO="fork/project", EG_V2_CATALOG_REVIEW=invoke.review)
            self.assertEqual(proc.returncode, 3, proc.stderr + proc.stdout)
            self.assertEqual(json.loads(proc.stdout)["execution_status"], "FORK_PLAN_ONLY")
            self.assertFalse((Path(d) / "proposed-ran").exists())

    @unittest.skipUnless(os.name == "posix", "POSIX Git index and executable mode fixture")
    def test_hosted_governance_checkout_refuses_hidden_flags_and_mode_drift(self):
        with tempfile.TemporaryDirectory() as d:
            invoke, _, governance, git = self.fixture(Path(d), "lightweight")
            relative = "skills/ci-governance/scripts/ci-router.py"
            router = governance / relative
            original = router.read_bytes()
            for flag, undo in (("--assume-unchanged", "--no-assume-unchanged"),
                               ("--skip-worktree", "--no-skip-worktree")):
                with self.subTest(flag=flag):
                    git(governance, "update-index", flag, relative)
                    # A hidden flag alone is unsupported even before byte drift.
                    proc = invoke()
                    self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
                    self.assertIn("V2_HOST_GOVERNANCE_CHECKOUT_MISMATCH", proc.stderr)
                    self.assertFalse(proc.stdout)
                    router.write_bytes(original + b"\n# hidden change\n")
                    proc = invoke()
                    self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
                    self.assertIn("V2_HOST_GOVERNANCE_CHECKOUT_MISMATCH", proc.stderr)
                    self.assertFalse(proc.stdout)
                    git(governance, "update-index", undo, relative)
                    router.write_bytes(original)
            git(governance, "config", "core.fileMode", "false")
            old_mode = router.stat().st_mode
            router.chmod(old_mode ^ 0o100)
            proc = invoke()
            self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
            self.assertIn("V2_HOST_GOVERNANCE_CHECKOUT_MISMATCH", proc.stderr)
            self.assertFalse(proc.stdout)
            router.chmod(old_mode)
            proc = invoke()
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertTrue(json.loads(proc.stdout)["governance_postcheck"])

    def test_hosted_v2_refuses_untrusted_context_and_dirty_governance(self):
        with tempfile.TemporaryDirectory() as d:
            invoke, _, governance, _ = self.fixture(Path(d), "lightweight")
            for overrides in (
                {"GITHUB_EVENT_NAME": "pull_request_target"},
                {"EG_PR_DRAFT": "true"}, {"EG_HEAD_REPO": "malformed"},
                {"EG_BASE_REF": "other"}, {"RUNNER_ENVIRONMENT": "self-hosted"},
                {"RUNNER_OS": "macOS"}, {"EG_WORKFLOW_REF": "refs/heads/main"},
                {"EG_HEAD_SHA": "0"*40}, {"EG_ROUTER_SHA": "0"*40},
                {"GITHUB_RUN_ATTEMPT": "0"}):
                with self.subTest(overrides=overrides):
                    proc = invoke(**overrides)
                    self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
                    self.assertIn("EG_V2_HOSTED_EXECUTION_FAILED", proc.stderr)
                    self.assertFalse(proc.stdout)
            (governance / "dirty").write_text("unexpected")
            proc = invoke()
            self.assertEqual(proc.returncode, 2, proc.stderr + proc.stdout)
            self.assertIn("V2_HOST_GOVERNANCE_CHECKOUT_MISMATCH", proc.stderr)

class AcceptedRunTests(unittest.TestCase):
    def fixture(self, root, mode="lightweight", behavior="pass", gitlink=False):
        def git(*args):
            return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()
        root.mkdir()
        git("init", "-q")
        git("config", "user.name", "test")
        git("config", "user.email", "test@example.invalid")
        (root / ".github").mkdir()
        (root / "src").mkdir()
        cfg = AcceptedPlanTests.cfg(mode)
        record = root.parent / "calls"
        def command(name, fail=False):
            code = "from pathlib import Path; p=Path("+repr(str(record))+"); p.write_text((p.read_text() if p.exists() else '')+"+repr(name+"\n")+")"
            if fail:
                code += "; raise SystemExit(7)"
            return [sys.executable, "-c", code]
        for lane in cfg["tests"][:3]:
            lane["command"] = command(lane["id"], behavior == "fail" and lane["id"] == "unit")
        cfg["tests"][0]["setup"] = [command("setup")]
        if behavior.startswith("junit-"):
            cfg["tests"][0]["setup"] = [[sys.executable, "-c",
                "import os; assert 'EG_CI_JUNIT_PATH' not in os.environ"]]
            cfg["tests"][0]["command"] = [sys.executable, "-c",
                "import os; assert 'EG_CI_JUNIT_PATH' not in os.environ"]
            for lane in cfg["tests"][1:3]:
                lid = lane["id"]
                xml = '<testsuite tests="1"><testcase name="'+lid+'"/></testsuite>'
                if behavior == "junit-repeat":
                    xml = '<testsuite><testcase name="same"/></testsuite>'
                elif lid == "unit" and behavior == "junit-skip":
                    xml = '<testsuite><testcase name="skip"><skipped/></testcase></testsuite>'
                elif lid == "unit" and behavior == "junit-partial":
                    xml = '<testsuite><testcase name="pass"/><testcase name="skip"><skipped/></testcase></testsuite>'
                elif lid == "unit" and behavior == "junit-policy":
                    xml = '<testsuite><testcase name="pass"/><testcase classname="C" name="optional"><skipped type="pytest.skip"/></testcase></testsuite>'
                elif lid == "unit" and behavior == "junit-zero":
                    xml = '<testsuite tests="0"/>'
                elif lid == "unit" and behavior == "junit-conflict":
                    xml = '<testsuite><testcase name="fail"><failure/></testcase></testsuite>'
                code = "import os; from pathlib import Path; p=Path(os.environ['EG_CI_JUNIT_PATH']); assert not p.exists(); "
                if behavior == "junit-host":
                    code += "assert all(k not in os.environ for k in ('GITHUB_ENV','GITHUB_OUTPUT','GH_TOKEN','ACTIONS_RUNTIME_TOKEN')); "
                if lid == "unit" and behavior in ("junit-missing", "junit-policy-missing"):
                    code += "pass"
                elif lid == "unit" and behavior == "junit-symlink":
                    code += "p.symlink_to('/dev/null')"
                elif lid == "unit" and behavior == "junit-fifo":
                    code += "os.mkfifo(p)"
                elif lid == "unit" and behavior == "junit-large":
                    code += "p.write_bytes(b'x' * 512001)"
                else:
                    code += "p.write_text("+repr(xml)+")"
                lane["command"] = [sys.executable, "-c", code]
        if behavior in ("junit-command", "junit-command-fail"):
            cfg["tests"][2]["evidence_kind"] = "command"
            cfg["tests"][2]["command"] = [sys.executable, "-c",
                "import os; assert 'EG_CI_JUNIT_PATH' not in os.environ; "
                + ("raise SystemExit(7)" if behavior.endswith("-fail") else "pass")]
        if behavior == "dirty":
            cfg["tests"][1]["command"] = [sys.executable, "-c", "from pathlib import Path; Path('src/worker.py').write_text('dirty')"]
        if behavior == "wrong-runner":
            cfg["tests"][2]["runner"] = ["macos-latest"]
        if behavior == "gitlink-dirty":
            cfg["tests"][1]["command"] = [sys.executable, "-c",
                "from pathlib import Path; Path('vendor/dependency/hidden').write_text('dirty')"]
        if behavior == "junit-policy-gate":
            cfg["tests"][1]["command"] = ["python3", "scripts/ci-python-junit.py", "pytest",
                                           "--reject-xpass", "tests/test_probe.py"]
        (root / ".github/ci-capabilities-v2.json").write_text(json.dumps(cfg))
        if behavior in ("junit-policy", "junit-policy-missing", "junit-policy-gate"):
            (root / ".github/ci-skip-policy.json").write_text(json.dumps({
                "contract": "EG_SKIP_POLICY_V1", "lane_id": "unit", "rules": [
                    {"classname": "C", "name": "optional", "condition": "runtime-unavailable"}]}))
        (root / ".gitignore").write_text("ignored/\n")
        (root / "src/worker.py").write_text("x=1\n")
        if gitlink:
            (root / "vendor/dependency").mkdir(parents=True)
            (root / ".gitmodules").write_text(
                '[submodule "vendor/dependency"]\n\tpath = vendor/dependency\n\turl = https://example.invalid/dependency.git\n')
        git("add", "-A")
        if gitlink:
            git("update-index", "--add", "--cacheinfo", "160000," + "a"*40 + ",vendor/dependency")
        git("commit", "-qm", "base")
        base = git("rev-parse", "HEAD")
        git("update-ref", "refs/remotes/origin/main", base)
        git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        (root / "src/worker.py").write_text("x=2\n")
        git("commit", "-qam", "head")
        head = git("rev-parse", "HEAD")
        def invoke(mode, *flags):
            return subprocess.run([sys.executable, str(SCRIPT), mode, "--repo-root", str(root),
                                   "--trusted-ref", "auto", "--head", head, *flags],
                                  capture_output=True, text=True)
        p = invoke("accepted-plan")
        self.assertEqual(p.returncode, 0, p.stderr)
        plan = json.loads(p.stdout)
        self.assertEqual(plan["plan_status"], "READY_FOR_HOST_REVIEW")
        def run(*flags):
            return invoke("accepted-run", "--expect-plan-sha256", plan["plan_sha256"],
                          "--runner-label", "ubuntu-latest", *flags)
        return git, invoke, run, plan, record

    def test_explicit_execution_both_modes_reuses_lane_runner_in_order(self):
        for mode in ("domain", "lightweight"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as d:
                _, _, run, plan, record = self.fixture(Path(d)/"repo", mode)
                p = run()
                self.assertEqual(p.returncode, 0, p.stderr)
                receipt = json.loads(p.stdout)
                self.assertEqual(receipt["contract"], ci.ACCEPTED_V2_RUN)
                self.assertEqual(receipt["plan_sha256"], plan["plan_sha256"])
                self.assertEqual(receipt["command_status"], "ALL_SELECTED_COMMANDS_EXIT_ZERO")
                self.assertEqual([x["id"] for x in receipt["lane_receipts"]], ["lint", "unit", "integration"])
                self.assertEqual([x["command_exit_code"] for x in receipt["lane_receipts"]], [0, 0, 0])
                self.assertEqual(record.read_text().splitlines(), ["setup", "lint", "unit", "integration"])
                self.assertTrue(receipt["checkout_git_boundary_checks_passed"])
                self.assertEqual(receipt["test_status"], "UNVERIFIED")
                self.assertFalse(receipt["test_report_collected"])
                self.assertFalse(receipt["runner_identity_verified"])
                self.assertFalse(receipt["checkout_byte_attestation"])
                self.assertFalse(receipt["sandbox_provided"])
                self.assertEqual(receipt["merge_readiness"], "UNVERIFIED")
                self.assertEqual(receipt["pruned_lane_ids"], [])

    def test_formal_fork_plan_requires_safe_hosted_dependencies_and_cannot_execute(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "repo"
            root.mkdir()
            def git(*argv):
                return subprocess.check_output(["git", "-C", str(root), *argv],
                                               text=True).strip()
            git("init", "-q", "-b", "main")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.invalid")
            (root / ".github").mkdir()
            (root / "src").mkdir()
            path = root / ".github/ci-capabilities-v2.json"
            marker = Path(d) / "executed"
            cfg = {"contract": "EG_CI_CAPABILITIES_V2", "mode": "lightweight",
                   "adapter": "python-unittest", "tests": [
                       {"id": "static", "tier": "V0", "scope": "affected", "paths": ["src/**"],
                        "runner": ["ubuntu-latest"], "fork_safe": True, "command": ["true"]},
                       {"id": "unit", "tier": "V2", "scope": "affected", "paths": ["src/**"],
                        "runner": ["ubuntu-latest"], "fork_safe": True, "requires": ["static"],
                        "command": [sys.executable, "-c", "open(" + repr(str(marker)) + ", 'w').close()"]}]}
            path.write_text(json.dumps(cfg))
            source = root / "src/worker.py"
            source.write_text("x=1\n")
            git("add", "-A")
            git("commit", "-qm", "accepted")
            base = git("rev-parse", "HEAD")
            git("update-ref", "refs/remotes/origin/main", base)
            git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
            source.write_text("x=2\n")
            git("commit", "-qam", "candidate")
            head = git("rev-parse", "HEAD")
            def invoke(mode, *flags):
                return subprocess.run([sys.executable, "-I", "-B", str(SCRIPT), mode,
                    "--repo-root", str(root), "--trusted-ref", "auto", "--default-branch", "main",
                    "--base", base, "--head", head, "--config-path", ".github/ci-capabilities-v2.json",
                    "--source-trust", "fork", *flags], capture_output=True, text=True)
            proc = invoke("accepted-plan")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            plan = json.loads(proc.stdout)
            self.assertEqual(plan["source_trust"], "fork")
            self.assertEqual(plan["selected_lane_ids"], ["static", "unit"])
            self.assertFalse(plan["execution_allowed"])
            self.assertEqual(plan["plan_status"], "READY_FOR_HOST_REVIEW")
            run = invoke("accepted-run", "--expect-plan-sha256", plan["plan_sha256"],
                         "--runner-label", "ubuntu-latest", "--collect-junit")
            self.assertEqual(run.returncode, 2, run.stderr)
            self.assertIn("FORK_EXECUTION_REQUIRES_DEDICATED_HOSTED_BOUNDARY", run.stderr)
            self.assertFalse(marker.exists())
            for mode in ("lightweight", "domain"):
                for unsafe in ("prerequisite", "runner"):
                    config = json.loads(json.dumps(cfg))
                    config["mode"] = mode
                    if mode == "domain":
                        config.pop("adapter")
                        config["domains"] = [{"id": "app", "paths": ["src/**"]}]
                        for lane in config["tests"]:
                            lane["domains"] = ["app"]
                    if unsafe == "prerequisite":
                        config["tests"][0]["fork_safe"] = False
                    else:
                        config["tests"][1]["runner"] = ["ubuntu-24.04"]
                    cls = ci.classification_preview(config, ["src/worker.py"], base, head, "d"*64,
                        change_events={"src/worker.py": [{"status": "modified", "git_status": "M"}]})
                    blocked = ci.accepted_v2_plan(config, cls, "refs/remotes/origin/main",
                                                  ".github/ci-capabilities-v2.json", source_trust="fork")
                    self.assertEqual(blocked["plan_status"], "BLOCKED_REVIEW")
                    self.assertEqual(blocked["lane_specs"], [])
                    self.assertTrue(blocked["mapping_issues"])
            review = invoke("accepted-plan", "--reviewed-catalog-sha256", "a"*64)
            self.assertEqual(review.returncode, 2)
            self.assertIn("FORK_CATALOG_REVIEW_NOT_AUTHORIZED", review.stderr)
            self.assertFalse(marker.exists())

    def test_reviewed_formal_catalog_change_executes_only_accepted_recipes(self):
        import copy
        import hashlib
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "repo"
            root.mkdir()
            def git(*argv):
                return subprocess.check_output(["git", "-C", str(root), *argv],
                                               text=True).strip()
            git("init", "-q", "-b", "main")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.invalid")
            (root / ".github").mkdir()
            path = root / ".github/ci-capabilities-v2.json"
            outside = Path(d) / "unaccepted-command-ran"
            xml = '<testsuite tests="1"><testcase name="accepted"/></testsuite>'
            accepted = {"contract": "EG_CI_CAPABILITIES_V2", "mode": "lightweight",
                        "adapter": "python-unittest", "tests": [
                {"id": "unit", "tier": "V2", "scope": "affected", "paths": [".github/**"],
                 "runner": ["ubuntu-latest"], "command": [sys.executable, "-c",
                 "import os; from pathlib import Path; Path(os.environ['EG_CI_JUNIT_PATH']).write_text("
                 + repr(xml) + ")"]}]}
            path.write_text(json.dumps(accepted))
            git("add", "-A")
            git("commit", "-qm", "accepted")
            base = git("rev-parse", "HEAD")
            git("update-ref", "refs/remotes/origin/main", base)
            git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
            proposal = copy.deepcopy(accepted)
            proposal["tests"][0]["command"] = [
                sys.executable, "-c", "from pathlib import Path; Path(" + repr(str(outside)) + ").touch()"]
            def commit(value):
                path.write_text(json.dumps(value))
                git("commit", "-qam", "proposal")
                return git("rev-parse", "HEAD"), hashlib.sha256(path.read_bytes()).hexdigest()
            head, reviewed = commit(proposal)
            def invoke(mode, *flags):
                return subprocess.run([sys.executable, "-I", "-B", str(SCRIPT), mode,
                    "--repo-root", str(root), "--trusted-ref", "auto", "--default-branch", "main",
                    "--base", base, "--head", head, "--config-path", ".github/ci-capabilities-v2.json",
                    *flags], capture_output=True, text=True)
            no_review = invoke("accepted-plan")
            self.assertEqual(no_review.returncode, 2)
            self.assertIn("CATALOG_CHANGE_REQUIRES_REVIEW", no_review.stderr)
            bad = invoke("accepted-plan", "--reviewed-catalog-sha256", "0"*64)
            self.assertEqual(bad.returncode, 2)
            self.assertIn("V2_CATALOG_REVIEW_DIGEST_OR_PATH_MISMATCH", bad.stderr)
            flags = ["--reviewed-catalog-sha256", reviewed]
            proc = invoke("accepted-plan", *flags)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            plan = json.loads(proc.stdout)
            self.assertEqual(plan["plan_status"], "READY_FOR_HOST_REVIEW")
            self.assertEqual(plan["lane_specs"][0]["command"], accepted["tests"][0]["command"])
            self.assertEqual(plan["catalog_change_review"]["candidate_config_sha256"], reviewed)
            self.assertFalse(outside.exists())
            run_flags = ["--expect-plan-sha256", plan["plan_sha256"],
                         "--runner-label", "ubuntu-latest", "--collect-junit"]
            self.assertEqual(invoke("accepted-run", *run_flags).returncode, 2)
            result = invoke("accepted-run", *flags, *run_flags)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            receipt = json.loads(result.stdout)
            self.assertFalse(outside.exists())
            self.assertEqual(receipt["catalog_change_review"], plan["catalog_change_review"])
            self.assertFalse(ci.validate_accepted_v2_receipt(plan, receipt, ["ubuntu-latest"]))
            self.assertTrue(ci.validate_accepted_v2_receipt(
                plan, receipt, ["ubuntu-latest"], reviewed_catalog_sha256=reviewed))
            tampered = dict(receipt, catalog_change_review={})
            self.assertFalse(ci.validate_accepted_v2_receipt(
                plan, tampered, ["ubuntu-latest"], reviewed_catalog_sha256=reviewed))
            proposal["tests"][0]["paths"] = ["src/**"]
            head, reviewed = commit(proposal)
            invalid = invoke("accepted-plan", "--reviewed-catalog-sha256", reviewed)
            self.assertEqual(invalid.returncode, 2)
            self.assertIn("V2_CATALOG_REVIEW_INVENTORY_BLOCKED", invalid.stderr)
            self.assertFalse(outside.exists())

            # Issue #190: a first module can be fully inventoried in its
            # reviewed candidate catalog but absent from accepted-base routes.
            # Capture the current fail-closed baseline before policy changes.
            proposal = copy.deepcopy(accepted)
            proposal["tests"].append({
                "id": "nas-unit", "tier": "V2", "scope": "affected",
                "paths": ["nas/**"], "runner": ["ubuntu-latest"],
                "command": [sys.executable, "-c",
                            "from pathlib import Path; Path(" + repr(str(outside)) + ").touch()"]})
            (root / "nas").mkdir()
            (root / "nas" / "engine.py").write_text("VALUE = 1\n")
            (root / "nas" / "compose.yml").write_text("services: {}\n")
            proposal["classification"] = {"BUILD_CONFIG": ["nas/compose.yml"]}
            git("add", "nas/engine.py", "nas/compose.yml")
            head, reviewed = commit(proposal)
            proc = invoke("accepted-plan", "--reviewed-catalog-sha256", reviewed)
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            plan = json.loads(proc.stdout)
            self.assertEqual(plan["catalog_change_review"]["inventory_status"], "VALID")
            self.assertFalse(plan["catalog_change_review"]["candidate_catalog_recipes_selected"])
            self.assertEqual(plan["plan_status"], "BLOCKED_REVIEW")
            self.assertTrue(any(issue.get("path") == "nas/engine.py"
                                for issue in plan["mapping_issues"]), plan)
            self.assertEqual(plan["lane_specs"], [])
            self.assertFalse(plan["execution_allowed"])
            result = invoke("accepted-run", "--reviewed-catalog-sha256", reviewed,
                            "--expect-plan-sha256", plan["plan_sha256"],
                            "--runner-label", "ubuntu-latest", "--collect-junit")
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertFalse(outside.exists())
            scope = plan["catalog_onboarding"]
            self.assertEqual(scope["review_status"], "EVIDENCE_REQUIRED")
            self.assertEqual([row["path"] for row in scope["scope"]["paths"]],
                             ["nas/compose.yml", "nas/engine.py"])
            self.assertEqual(scope["scope"]["paths"][0]["candidate_kind"], "BUILD_CONFIG")
            # Changing the classification must not make a command-only lane
            # or a lower test tier sufficient for the original path obligation.
            tree = git("rev-parse", head + "^{tree}")
            evidence = tree + ":123:1:456:" + scope["scope_sha256"]
            for bad in ("invalid", "0"*40 + evidence[40:], evidence[:-64] + "0"*64):
                proc = invoke("accepted-plan", "--reviewed-catalog-sha256", reviewed,
                              "--reviewed-onboarding-evidence", bad)
                self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            flags = ["--reviewed-catalog-sha256", reviewed, "--reviewed-onboarding-evidence", evidence]
            proc = invoke("accepted-plan", *flags)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            reviewed_plan = json.loads(proc.stdout)
            self.assertEqual(reviewed_plan["mapping_issues"], [])
            self.assertEqual(reviewed_plan["selected_lane_ids"], ["unit"])
            self.assertEqual(reviewed_plan["lane_specs"][0]["command"], accepted["tests"][0]["command"])
            self.assertEqual(reviewed_plan["catalog_onboarding"]["review_status"], "ADMIN_REVIEW_DECLARED")
            run_flags = ["--expect-plan-sha256", reviewed_plan["plan_sha256"],
                         "--runner-label", "ubuntu-latest", "--collect-junit"]
            run = invoke("accepted-run", *flags, *run_flags)
            self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
            receipt = json.loads(run.stdout)
            self.assertFalse(outside.exists())
            self.assertTrue(ci.validate_accepted_v2_receipt(reviewed_plan, receipt, ["ubuntu-latest"],
                reviewed_catalog_sha256=reviewed, reviewed_onboarding_evidence=evidence))
            self.assertFalse(ci.validate_accepted_v2_receipt(reviewed_plan, receipt, ["ubuntu-latest"],
                reviewed_catalog_sha256=reviewed))
            self.assertFalse(ci.validate_accepted_v2_receipt(reviewed_plan,
                dict(receipt, catalog_onboarding={}), ["ubuntu-latest"],
                reviewed_catalog_sha256=reviewed, reviewed_onboarding_evidence=evidence))
            (root / "nas" / "engine.py").write_text("VALUE = 2\n")
            git("commit", "-qam", "changed candidate")
            head = git("rev-parse", "HEAD")
            self.assertEqual(invoke("accepted-plan", *flags).returncode, 2)
            self.assertFalse(outside.exists())
            proposal["tests"][-1]["tier"] = "V1"
            proposal["tests"][-1]["evidence_kind"] = "command"
            head, reviewed = commit(proposal)
            proc = invoke("accepted-plan", "--reviewed-catalog-sha256", reviewed)
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            denied_plan = json.loads(proc.stdout)
            self.assertEqual(denied_plan["plan_status"], "BLOCKED_REVIEW")
            self.assertNotIn("catalog_onboarding", denied_plan)
            self.assertFalse(outside.exists())

    def test_reviewed_catalog_retirement_preserves_accepted_deleted_target_obligation(self):
        # LibreTV #76: a valid replacement catalog cannot authorize removal
        # of a selected accepted recipe whose explicit test target is deleted.
        # Capture the fail-closed baseline before designing a transition.
        import copy
        import hashlib
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "repo"
            root.mkdir()
            def git(*args):
                return subprocess.check_output(["git", "-C", str(root), *args],
                                               text=True).strip()
            git("init", "-q", "-b", "main")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.invalid")
            (root / ".github").mkdir()
            (root / "tests").mkdir()
            catalog_path = root / ".github/ci-capabilities-v2.json"
            keep = "tests/keep.test.js"
            retired = "tests/retired.test.js"
            replacement = "tests/replacement.test.js"
            (root / keep).write_text("export const keep = 'retained';\n")
            (root / retired).write_text("export const obsoleteRuntime = 'retired module';\n")
            # Synthetic adapter for the central execution-contract test only.
            # A candidate or retired command must not be invoked.
            adapter = root / ".github/ci/ci-node-junit.py"
            adapter.parent.mkdir()
            adapter.write_text(
                "import os, sys\nfrom pathlib import Path\n"
                "assert sys.argv[1:] == ['--file', 'tests/keep.test.js']\n"
                "Path(os.environ['EG_CI_JUNIT_PATH']).write_text("
                "'<testsuite tests=\"1\"><testcase name=\"retained\"/></testsuite>')\n")
            def lane(lane_id, target, paths):
                return {"id": lane_id, "tier": "V2", "scope": "affected",
                        "paths": paths, "runner": ["ubuntu-latest"],
                        "command": ["python3", "-I", "-B", ".github/ci/ci-node-junit.py",
                                    "--file", target]}
            accepted = {"contract": "EG_CI_CAPABILITIES_V2", "mode": "lightweight",
                        "adapter": "node", "tests": [
                            lane("keep", keep, [".github/**", keep]),
                            lane("retired-runtime", retired, [".github/**", retired])]}
            catalog_path.write_text(json.dumps(accepted))
            git("add", "-A")
            git("commit", "-qm", "accepted")
            base = git("rev-parse", "HEAD")
            git("update-ref", "refs/remotes/origin/main", base)
            git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
            candidate = copy.deepcopy(accepted)
            candidate["tests"].pop()
            git("rm", retired)
            catalog_path.write_text(json.dumps(candidate))
            git("add", "-A")
            git("commit", "-qm", "retire obsolete test")
            def invoke(mode, *flags):
                head = git("rev-parse", "HEAD")
                return subprocess.run([sys.executable, "-I", "-B", str(SCRIPT),
                    mode, "--repo-root", str(root), "--trusted-ref", "auto",
                    "--default-branch", "main", "--base", base, "--head", head,
                    "--config-path", ".github/ci-capabilities-v2.json", "--stage", "ready",
                    *flags], capture_output=True, text=True)
            def plan(*flags):
                return invoke("accepted-plan", *flags)
            no_review = plan()
            self.assertEqual(no_review.returncode, 2)
            self.assertIn("CATALOG_CHANGE_REQUIRES_REVIEW", no_review.stderr)
            reviewed = hashlib.sha256(catalog_path.read_bytes()).hexdigest()
            result = plan("--reviewed-catalog-sha256", reviewed)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            report = json.loads(result.stdout)
            self.assertEqual(report["catalog_change_review"]["inventory_status"], "VALID")
            self.assertFalse(report["catalog_change_review"]["candidate_catalog_recipes_selected"])
            self.assertIn("retired-runtime", report["selected_lane_ids"])
            self.assertFalse((root / retired).exists())
            self.assertFalse(report["execution_allowed"])
            self.assertEqual(report["plan_status"], "BLOCKED_REVIEW")
            self.assertEqual(report["lane_specs"], [])
            self.assertIn({"code": "V2_CATALOG_RETIREMENT_TRANSITION_REQUIRED"},
                          report["mapping_issues"])
            review = report["catalog_retirement"]
            self.assertEqual(review["review_status"], "TRANSITION_REQUIRED")
            self.assertEqual(review["scope"]["retired_lanes"], [{
                "lane_id": "retired-runtime", "accepted_targets": [retired],
                "missing_targets": [retired], "exact_deleted_targets": [retired],
                "retained_dependents": [], "blockers": []}])
            self.assertEqual(review["scope"]["new_candidate_lane_ids"], [])
            self.assertEqual(review["scope"]["base"], base)
            self.assertEqual(review["scope"]["tested_tree"], git("rev-parse", "HEAD^{tree}"))
            self.assertEqual(review["scope"]["candidate_catalog_sha256"], reviewed)
            self.assertEqual(review["scope_sha256"], ci._onboarding_scope_digest(review["scope"]))
            self.assertFalse(review["candidate_recipes_executed"])
            self.assertEqual(review["merge_authority"], "NONE")
            self.assertTrue(ci.accepted_plan_digest_valid(report))
            previous_scope = review["scope_sha256"]
            # First-module onboarding cannot remove the accepted retired lane.
            candidate["tests"].append(lane("docker-runtime", replacement, [replacement]))
            (root / replacement).write_text("export const newDockerTransport = 47;\n")
            catalog_path.write_text(json.dumps(candidate))
            git("add", "-A")
            git("commit", "-qm", "add replacement")
            reviewed = hashlib.sha256(catalog_path.read_bytes()).hexdigest()
            result = plan("--reviewed-catalog-sha256", reviewed)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            report = json.loads(result.stdout)
            self.assertIn("retired-runtime", report["selected_lane_ids"])
            self.assertNotIn("docker-runtime", report["selected_lane_ids"])
            self.assertFalse(report["catalog_change_review"]["candidate_catalog_recipes_selected"])
            self.assertFalse(report["execution_allowed"])
            self.assertEqual(report["plan_status"], "BLOCKED_REVIEW")
            self.assertEqual(report["lane_specs"], [])
            review = report["catalog_retirement"]
            self.assertEqual(review["scope"]["new_candidate_lane_ids"], ["docker-runtime"])
            self.assertEqual(review["scope"]["retained_accepted_lane_ids"], ["keep"])
            self.assertEqual(review["scope"]["required_candidate_lane_ids"], ["docker-runtime", "keep"])
            self.assertEqual(review["scope"]["candidate_tracked_node_tests"], [keep, replacement])
            self.assertNotEqual(review["scope_sha256"], previous_scope)
            self.assertEqual(review["scope_sha256"], ci._onboarding_scope_digest(review["scope"]))
            # An arbitrary evidence reference must never authorize retirement.
            forged = git("rev-parse", "HEAD^{tree}") + ":123:1:456:" + review["scope_sha256"]
            denied = plan("--reviewed-catalog-sha256", reviewed,
                          "--reviewed-onboarding-evidence", forged)
            if denied.returncode == 0:
                blocked = json.loads(denied.stdout)
                self.assertEqual(blocked["plan_status"], "BLOCKED_REVIEW")
                self.assertEqual(blocked["lane_specs"], [])
            else:
                self.assertEqual(denied.returncode, 2)

            self.assertEqual(review["scope"]["transition_blockers"], [])
            self.assertIn(replacement, review["scope"]["reviewed_new_paths"])
            declaration = git("rev-parse", "HEAD^{tree}") + ":123:1:456:" + review["scope_sha256"]
            flags = ["--reviewed-catalog-sha256", reviewed,
                     "--reviewed-retirement-evidence", declaration]
            for bad in ("invalid", "0"*40 + declaration[40:], declaration[:-64] + "0"*64):
                proc = plan("--reviewed-catalog-sha256", reviewed,
                            "--reviewed-retirement-evidence", bad)
                self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            approved = plan(*flags)
            self.assertEqual(approved.returncode, 0, approved.stdout + approved.stderr)
            approved_plan = json.loads(approved.stdout)
            self.assertEqual(approved_plan["plan_status"], "READY_FOR_HOST_REVIEW")
            self.assertEqual(approved_plan["selected_lane_ids"], ["keep"])
            self.assertEqual(approved_plan["retained_lane_ids"], ["keep"])
            self.assertEqual(approved_plan["pruned_lane_ids"], [])
            self.assertEqual(approved_plan["lane_specs"][0]["command"],
                             accepted["tests"][0]["command"])
            self.assertEqual(approved_plan["catalog_retirement"]["review_status"],
                             "ADMIN_REVIEW_DECLARED")
            self.assertTrue(ci.accepted_plan_digest_valid(approved_plan))
            run_flags = ["--expect-plan-sha256", approved_plan["plan_sha256"],
                         "--runner-label", "ubuntu-latest", "--collect-junit"]
            self.assertNotEqual(invoke("accepted-run", "--reviewed-catalog-sha256",
                                       reviewed, *run_flags).returncode, 0)
            run = invoke("accepted-run", *flags, *run_flags)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            receipt = json.loads(run.stdout)
            self.assertEqual([r["id"] for r in receipt["lane_receipts"]], ["keep"])
            self.assertEqual(receipt["catalog_retirement"], approved_plan["catalog_retirement"])
            self.assertTrue(ci.validate_accepted_v2_receipt(approved_plan, receipt,
                ["ubuntu-latest"], reviewed_catalog_sha256=reviewed,
                reviewed_retirement_evidence=declaration))
            self.assertFalse(ci.validate_accepted_v2_receipt(approved_plan, receipt,
                ["ubuntu-latest"], reviewed_catalog_sha256=reviewed))
            tampered = dict(receipt, catalog_retirement={})
            self.assertFalse(ci.validate_accepted_v2_receipt(approved_plan, tampered,
                ["ubuntu-latest"], reviewed_catalog_sha256=reviewed,
                reviewed_retirement_evidence=declaration))

            # Exercise diagnostics against real Git events for ineligible lanes.
            def inspect(old, new):
                head = git("rev-parse", "HEAD")
                changed, entries = ci._committed_name_status_snapshot(root, base, head)
                events = ci.preview_change_events(root, base, head, changed, entries=entries)
                cls = {"changes": [{"path": p, "change_events": e}
                                   for p, e in events.items()]}
                result = {"selected_lane_ids": ["keep", "retired-runtime"],
                          "mapping_issues": [], "plan_status": "READY_FOR_HOST_REVIEW",
                          "lane_specs": [{"id": "keep"}, {"id": "retired-runtime"}]}
                report = ci._catalog_retirement_diagnostics(
                    root, base, head, old, new, hashlib.sha256(catalog_path.read_bytes()).hexdigest(),
                    cls, result)
                self.assertEqual(report["plan_status"], "BLOCKED_REVIEW")
                self.assertEqual(report["selected_lane_ids"], ["keep", "retired-runtime"])
                self.assertEqual(report["lane_specs"], [])
                return report["catalog_retirement"]["scope"]["retired_lanes"][0]

            partial = copy.deepcopy(accepted)
            partial["tests"][1]["command"].extend(["--file", keep])
            row = inspect(partial, candidate)
            self.assertEqual(row["missing_targets"], [retired])
            self.assertIn("NOT_ALL_TARGETS_REGULAR_EXACT_DELETIONS", row["blockers"])
            dependent = copy.deepcopy(accepted)
            dependent["tests"][0]["requires"] = ["retired-runtime"]
            row = inspect(dependent, candidate)
            self.assertEqual(row["retained_dependents"], ["keep"])
            self.assertIn("RETAINED_DEPENDENT_LANE", row["blockers"])

            git("checkout", "--detach", base)
            git("mv", retired, replacement)
            catalog_path.write_text(json.dumps(candidate))
            git("add", "-A")
            git("commit", "-qm", "rename is not a retirement")
            row = inspect(accepted, candidate)
            self.assertEqual(row["exact_deleted_targets"], [])
            self.assertIn("NOT_ALL_TARGETS_REGULAR_EXACT_DELETIONS", row["blockers"])

    def test_retirement_protected_deletion_requires_retained_minimum_depth(self):
        import hashlib
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "repo"
            root.mkdir()
            def git(*args):
                return subprocess.check_output(["git", "-C", str(root), *args],
                                               text=True).strip()
            git("init", "-q", "-b", "main")
            git("config", "user.name", "test")
            git("config", "user.email", "test@example.invalid")
            (root / ".github").mkdir()
            (root / "tests").mkdir()
            path = root / ".github/ci-capabilities-v2.json"
            keep = "tests/keep.test.js"
            retired = "tests/retired.test.js"
            (root / keep).write_text("export const keep = 1;\n")
            (root / retired).write_text("export const retired = 2;\n")
            (root / "package.json").write_text("{}")
            def lane(name, tier, target):
                return {"id": name, "tier": tier, "scope": "affected",
                        "paths": [".github/**", target, "package.json"],
                        "runner": ["ubuntu-latest"],
                        "command": ["python3", "-I", "-B", ".github/ci/ci-node-junit.py",
                                    "--file", target]}
            accepted = {"contract": "EG_CI_CAPABILITIES_V2", "mode": "lightweight",
                        "adapter": "node", "tests": [
                            lane("keep", "V1", keep), lane("retired", "V2", retired)]}
            path.write_text(json.dumps(accepted))
            git("add", "-A")
            git("commit", "-qm", "accepted")
            base = git("rev-parse", "HEAD")
            git("update-ref", "refs/remotes/origin/main", base)
            git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
            git("rm", retired, "package.json")
            # The candidate is internally mapped but no retained accepted
            # recipe meets the original V2 dependency deletion floor.
            replacement = "tests/replacement.test.js"
            (root / replacement).write_text("export const replacement = 'different';\n")
            proposal = dict(accepted, tests=[accepted["tests"][0],
                                             lane("replacement", "V2", replacement)])
            path.write_text(json.dumps(proposal))
            git("add", "-A")
            git("commit", "-qm", "proposal")
            head = git("rev-parse", "HEAD")
            reviewed = hashlib.sha256(path.read_bytes()).hexdigest()
            args = [sys.executable, "-I", "-B", str(SCRIPT), "accepted-plan",
                    "--repo-root", str(root), "--trusted-ref", "auto", "--default-branch", "main",
                    "--base", base, "--head", head, "--stage", "ready",
                    "--reviewed-catalog-sha256", reviewed]
            proc = subprocess.run(args, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            plan = json.loads(proc.stdout)
            review = plan["catalog_retirement"]
            self.assertIn("RETIREMENT_PROTECTED_REMOVAL:package.json",
                          review["scope"]["transition_blockers"])
            self.assertEqual(plan["plan_status"], "BLOCKED_REVIEW")
            evidence = git("rev-parse", "HEAD^{tree}") + ":123:1:456:" + review["scope_sha256"]
            proc = subprocess.run(args + ["--reviewed-retirement-evidence", evidence],
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertIn("V2_RETIREMENT_TRANSITION_INELIGIBLE", proc.stderr)

    def test_central_v2_receipt_binds_plan_identity_and_lane_evidence(self):
        import copy
        import hashlib
        for mode in ("domain", "lightweight"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as d:
                _, _, run, plan, _ = self.fixture(Path(d)/"repo", mode, behavior="junit-pass")
                proc = run("--collect-junit")
                self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
                receipt = json.loads(proc.stdout)
                labels = ["ubuntu-latest"]
                self.assertTrue(ci.validate_accepted_v2_receipt(plan, receipt, labels))
                for field, value in (
                    ("base", "a"*40), ("head", "b"*40),
                    ("config_ref", "c"*40), ("config_sha256", "d"*64),
                    ("plan_sha256", "e"*64), ("accepted_ref", "refs/remotes/origin/other"),
                    ("mode", "other"), ("stage", "release"), ("runner_labels", []),
                    ("execution_authority", "REMOTE_AUTHORIZED"),
                    ("runner_identity_verified", True), ("merge_readiness", "READY"),
                    ("report_provenance", "VERIFIED"), ("test_status", "PASS"),
                    ("lane_receipts", []), ("stop_reason", "failure"),
                    ("skip_policy_review_request", {})):
                    with self.subTest(field=field):
                        bad = dict(receipt, **{field: value})
                        self.assertFalse(ci.validate_accepted_v2_receipt(plan, bad, labels))
                self.assertFalse(ci.validate_accepted_v2_receipt(plan, receipt, ["macos-latest"]))
                self.assertFalse(ci.validate_accepted_v2_receipt(plan, receipt, [None]))
                self.assertFalse(ci.validate_accepted_v2_receipt([], receipt, labels))
                self.assertFalse(ci.validate_accepted_v2_receipt(plan, None, labels))
                changed = copy.deepcopy(plan)
                changed["lane_specs"][1]["command"] = ["false"]
                self.assertFalse(ci.validate_accepted_v2_receipt(changed, receipt, labels))
                changed_source = copy.deepcopy(plan)
                changed_source["config_source"] = "HOSTED_INTERNAL_CANDIDATE_CATALOG"
                changed_source["plan_sha256"] = ci.accepted_plan_digest(changed_source)
                changed_receipt = copy.deepcopy(receipt)
                changed_receipt["plan_sha256"] = changed_source["plan_sha256"]
                self.assertFalse(ci.validate_accepted_v2_receipt(changed_source, changed_receipt, labels))
                self.assertFalse(ci.validate_accepted_v2_receipt(
                    changed_source, changed_receipt, labels, allow_hosted_candidate_catalog=True))
                # Even a recomputed digest cannot make an invalid dependency order valid.
                changed = copy.deepcopy(plan)
                changed["lane_specs"][0]["requires"] = ["integration"]
                changed.pop("plan_sha256")
                changed["plan_sha256"] = hashlib.sha256(json.dumps(
                    changed, sort_keys=True, separators=(",", ":"),
                    ensure_ascii=True).encode("ascii")).hexdigest()
                self.assertFalse(ci.validate_accepted_v2_receipt(
                    changed, dict(receipt, plan_sha256=changed["plan_sha256"]), labels))
                duplicate = copy.deepcopy(receipt)
                duplicate["lane_receipts"][2]["test_report"]["report_sha256"] = (
                    duplicate["lane_receipts"][1]["test_report"]["report_sha256"])
                self.assertFalse(ci.validate_accepted_v2_receipt(plan, duplicate, labels))

    def test_failure_and_checkout_drift_preserve_unexecuted_receipts(self):
        for behavior in ("fail", "dirty"):
            with self.subTest(behavior=behavior), tempfile.TemporaryDirectory() as d:
                _, _, run, _, record = self.fixture(Path(d)/"repo", behavior=behavior)
                p = run()
                self.assertEqual(p.returncode, 1, p.stderr)
                receipt = json.loads(p.stdout)
                self.assertEqual(receipt["command_status"], "INCOMPLETE_OR_FAILED")
                self.assertEqual(receipt["lane_receipts"][-1]["status"], "NOT_RUN")
                self.assertIsNone(receipt["lane_receipts"][-1]["command_exit_code"])
                self.assertNotIn("integration", record.read_text())
                if behavior == "fail":
                    self.assertEqual(receipt["lane_receipts"][1]["command_exit_code"], 7)
                    self.assertEqual(receipt["stop_reason"], "LANE_COMMAND_FAILED")
                else:
                    self.assertFalse(receipt["checkout_git_boundary_checks_passed"])
                    self.assertEqual(receipt["stop_reason"], "ACCEPTED_RUN_WORKTREE_NOT_CLEAN")

    def test_inert_gitlink_opt_in_is_exact_and_default_remains_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)/"repo"
            git, invoke, run, plan, record = self.fixture(root, gitlink=True)
            allowed = ("--allow-inert-gitlink", "vendor/dependency")
            self.assertIn("NONREGULAR_TREE", run().stderr)
            for flags in (("--allow-inert-gitlink", "vendor/*"),
                          ("--allow-inert-gitlink", "vendor/other"),
                          (*allowed, *allowed),
                          (*allowed, "--allow-inert-gitlink", "extra")):
                self.assertEqual(run(*flags).returncode, 2)
            self.assertEqual(invoke("accepted-plan", *allowed).returncode, 2)
            self.assertFalse(record.exists())
            path = root / "vendor/dependency"
            (path / ".git").write_text("gitdir: ../../.git")
            self.assertIn("GITLINK_NOT_INERT", run(*allowed).stderr)
            (path / ".git").unlink()
            (path / "hidden").write_text("dirty")
            self.assertIn("GITLINK_NOT_INERT", run(*allowed).stderr)
            (path / "hidden").unlink()
            path.rmdir()
            path.symlink_to(root / "src", target_is_directory=True)
            self.assertIn("GITLINK_PATH_NOT_DIRECTORY", run(*allowed).stderr)
            path.unlink()
            path.mkdir()
            git("update-index", "--cacheinfo", "160000," + "b"*40 + ",vendor/dependency")
            self.assertIn("GITLINK_PIN_CHANGED_OR_INVALID", run(*allowed).stderr)
            git("update-index", "--cacheinfo", "160000," + "a"*40 + ",vendor/dependency")
            self.assertFalse(record.exists())
            p = run(*allowed)
            self.assertEqual(p.returncode, 0, p.stderr)
            receipt = json.loads(p.stdout)
            self.assertEqual(receipt["host_declared_inert_gitlinks"], {"vendor/dependency": "a"*40})
            self.assertFalse(receipt["submodule_contents_verified"])
            self.assertTrue(receipt["checkout_git_boundary_checks_passed"])
            self.assertEqual(record.read_text().splitlines(), ["setup", "lint", "unit", "integration"])

    def test_inert_gitlink_contamination_stops_remaining_lanes(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)/"repo"
            _, _, run, _, record = self.fixture(root, behavior="gitlink-dirty", gitlink=True)
            p = run("--allow-inert-gitlink", "vendor/dependency")
            self.assertEqual(p.returncode, 1, p.stderr)
            receipt = json.loads(p.stdout)
            self.assertFalse(receipt["checkout_git_boundary_checks_passed"])
            self.assertEqual(receipt["stop_reason"], "ACCEPTED_RUN_GITLINK_NOT_INERT")
            self.assertEqual(receipt["lane_receipts"][-1]["status"], "NOT_RUN")
            self.assertNotIn("integration", record.read_text())

    def test_inert_gitlink_rejects_changed_manifest_or_commit_and_symlink(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)/"repo"
            git, _, _, plan, _ = self.fixture(root, gitlink=True)
            allowed = ["vendor/dependency"]
            self.assertEqual(ci._verify_inert_gitlinks(root, plan, allowed),
                             {"vendor/dependency": "a"*40})
            (root / ".gitmodules").write_text("changed")
            git("add", ".gitmodules")
            git("commit", "-qm", "change manifest")
            changed = dict(plan, head=git("rev-parse", "HEAD"))
            with self.assertRaisesRegex(ci.RouteError, "GITMODULES_CHANGED_OR_INVALID"):
                ci._verify_inert_gitlinks(root, changed, allowed)
            git("reset", "--hard", plan["head"])
            git("update-index", "--cacheinfo", "160000," + "b"*40 + ",vendor/dependency")
            git("commit", "-qm", "change pin")
            changed = dict(plan, head=git("rev-parse", "HEAD"))
            with self.assertRaisesRegex(ci.RouteError, "GITLINK_PIN_CHANGED_OR_INVALID"):
                ci._verify_inert_gitlinks(root, changed, allowed)
            git("reset", "--hard", plan["head"])
            (root / "extra-link").symlink_to("src/worker.py")
            git("add", "extra-link")
            git("commit", "-qm", "extra symlink")
            changed = dict(plan, head=git("rev-parse", "HEAD"))
            with self.assertRaisesRegex(ci.RouteError, "NONREGULAR_TREE"):
                ci._verify_inert_gitlinks(root, changed, allowed)


    def test_preflight_rejects_wrong_digest_runner_and_dirty_or_hidden_files(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)/"repo"
            git, invoke, run, plan, record = self.fixture(root)
            for flags in ([], ["--expect-plan-sha256", "0"*64, "--runner-label", "ubuntu-latest"],
                          ["--expect-plan-sha256", plan["plan_sha256"], "--runner-label", "macos-latest"],
                          ["--expect-plan-sha256", plan["plan_sha256"], "--runner-label", "ubuntu-latest", "--worktree"]):
                self.assertEqual(invoke("accepted-run", *flags).returncode, 2)
            self.assertEqual(invoke("accepted-plan", "--runner-label", "ubuntu-latest").returncode, 2)
            (root / "ignored").mkdir()
            (root / "ignored/file").write_text("ignored")
            self.assertEqual(run().returncode, 2)
            (root / "ignored/file").unlink()
            (root / "ignored").rmdir()
            git("update-index", "--assume-unchanged", "src/worker.py")
            self.assertIn("UNSUPPORTED_INDEX_FLAGS", run().stderr)
            git("update-index", "--no-assume-unchanged", "src/worker.py")
            (root / "src/worker.py").write_text("dirty")
            self.assertIn("WORKTREE_NOT_CLEAN", run().stderr)
            self.assertFalse(record.exists())
        with tempfile.TemporaryDirectory() as d:
            _, _, run, _, record = self.fixture(Path(d)/"repo", behavior="wrong-runner")
            self.assertIn("RUNNER_LABEL_MISMATCH", run().stderr)
            self.assertFalse(record.exists())


    @unittest.skipUnless(os.name == "posix", "POSIX report collection")
    def test_collected_junit_per_lane_and_v0_is_not_test_pass(self):
        for mode in ("domain", "lightweight"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as d:
                _, _, run, plan, _ = self.fixture(Path(d)/"repo", mode, "junit-pass")
                from unittest.mock import patch
                with patch.dict(os.environ, {"EG_CI_JUNIT_PATH": "/stale/report.xml"}):
                    p = run("--collect-junit")
                self.assertEqual(p.returncode, 0, p.stderr)
                result = json.loads(p.stdout)
                self.assertEqual(result["plan_sha256"], plan["plan_sha256"])
                self.assertEqual(result["reported_test_status"], "ALL_TEST_LANES_REPORT_NONEMPTY_PASS")
                self.assertTrue(result["test_report_collected"])
                self.assertEqual(result["report_provenance"], "COMMAND_GENERATED_UNVERIFIED")
                self.assertEqual(result["test_status"], "UNVERIFIED")
                self.assertEqual(result["merge_readiness"], "UNVERIFIED")
                reports = [row["test_report"] for row in result["lane_receipts"]]
                self.assertEqual(reports[0]["status"], "V0_NONTEST_COMMAND")
                self.assertIsNone(reports[0]["counts"])
                self.assertEqual([r["counts"]["passed"] for r in reports[1:]], [1, 1])
                self.assertNotEqual(reports[1]["report_sha256"], reports[2]["report_sha256"])
                self.assertNotIn("junit.xml", p.stdout)
                self.assertNotIn("testcase", p.stdout)

    @unittest.skipUnless(os.name == "posix", "POSIX report collection")
    def test_command_only_depth_does_not_fabricate_test_pass(self):
        import copy
        for mode in ("domain", "lightweight"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as d:
                _, _, run, plan, _ = self.fixture(Path(d)/"repo", mode, "junit-command")
                p = run("--collect-junit")
                self.assertEqual(p.returncode, 0, p.stderr)
                receipt = json.loads(p.stdout)
                row = receipt["lane_receipts"][2]
                self.assertEqual(row["tier"], "V2")
                self.assertEqual(row["test_report"], {"status": "NONTEST_COMMAND",
                    "counts": None, "report_sha256": None})
                self.assertTrue(ci.validate_accepted_v2_receipt(plan, receipt, ["ubuntu-latest"]))
                bad = copy.deepcopy(receipt)
                bad["lane_receipts"][2]["test_report"] = bad["lane_receipts"][1]["test_report"]
                self.assertFalse(ci.validate_accepted_v2_receipt(plan, bad, ["ubuntu-latest"]))
                self.assertEqual(receipt["lane_receipts"][1]["test_report"]["counts"]["passed"], 1)
            with tempfile.TemporaryDirectory() as d:
                _, _, run, _, _ = self.fixture(Path(d)/"repo", mode, "junit-command-fail")
                p = run("--collect-junit")
                self.assertEqual(p.returncode, 1, p.stderr)
                receipt = json.loads(p.stdout)
                self.assertEqual(receipt["stop_reason"], "LANE_COMMAND_FAILED")
                self.assertEqual(receipt["lane_receipts"][2]["command_exit_code"], 7)

    @unittest.skipUnless(os.name == "posix", "POSIX report collection")
    def test_missing_zero_skip_invalid_and_reused_reports_block(self):
        for behavior, status, lane_index in (
            ("junit-missing", "TEST_REPORT_MISSING", 1),
            ("junit-zero", "ZERO_TESTS_REPORTED", 1),
            ("junit-skip", "ALL_TESTS_SKIPPED_REPORTED", 1),
            ("junit-partial", "PARTIAL_SKIP_REPORTED", 1),
            ("junit-conflict", "EXIT_REPORT_CONFLICT", 1),
            ("junit-symlink", "INVALID_TEST_REPORT", 1),
            ("junit-fifo", "INVALID_TEST_REPORT", 1),
            ("junit-large", "INVALID_TEST_REPORT", 1),
            ("junit-repeat", "REPEATED_REPORT_BYTES", 2),
        ):
            with self.subTest(behavior=behavior), tempfile.TemporaryDirectory() as d:
                _, _, run, _, _ = self.fixture(Path(d)/"repo", behavior=behavior)
                p = run("--collect-junit")
                self.assertEqual(p.returncode, 1, p.stderr)
                result = json.loads(p.stdout)
                self.assertEqual(result["reported_test_status"], "REVIEW_REQUIRED")
                self.assertEqual(result["stop_reason"], "LANE_TEST_REPORT_REVIEW_REQUIRED")
                self.assertEqual(result["lane_receipts"][lane_index]["test_report"]["status"], status)
                if lane_index == 1:
                    self.assertEqual(result["lane_receipts"][2]["status"], "NOT_RUN")
                self.assertEqual(result["test_validity"], "UNVERIFIED")
                self.assertTrue(result["review_required"])


    @unittest.skipUnless(os.name == "posix", "POSIX report collection")
    def test_accepted_skip_review_is_bound_to_report_but_cannot_pass_gate(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "repo"
            git, invoke, run, plan, _ = self.fixture(root, behavior="junit-policy")
            path = root / ".github/ci-skip-policy.json"
            digest = ci.hashlib.sha256(path.read_bytes()).hexdigest()
            flags = ("--collect-junit", "--skip-policy-preview-digest", digest,
                     "--skip-policy-condition", "runtime-unavailable=true")
            strict = run("--collect-junit")
            self.assertEqual(strict.returncode, 1, strict.stderr)
            self.assertNotIn("skip_policy_preview", strict.stdout)
            p = run(*flags)
            self.assertEqual(p.returncode, 1, p.stderr)
            receipt = json.loads(p.stdout)
            self.assertEqual(receipt["plan_sha256"], plan["plan_sha256"])
            self.assertEqual(receipt["stop_reason"], "LANE_TEST_REPORT_REVIEW_REQUIRED")
            row = receipt["lane_receipts"][1]
            report = row["test_report"]
            preview = report["skip_policy_preview"]
            self.assertEqual(report["status"], "PARTIAL_SKIP_REPORTED")
            self.assertEqual(preview["status"], "PARTIAL_SKIP_POLICY_MATCH_REPORTED")
            self.assertEqual(preview["accepted_ref"], plan["base"])
            self.assertEqual(preview["accepted_policy_blob_sha256"], digest)
            self.assertEqual(preview["report_sha256"], report["report_sha256"])
            self.assertEqual(preview["command_exit_code"], row["command_exit_code"])
            request = receipt["skip_policy_review_request"]
            self.assertEqual(request["status"], preview["status"])
            self.assertEqual(request["strict_report_status"], "PARTIAL_SKIP_REPORTED")
            self.assertEqual(request["accepted_policy_blob_sha256"], digest)
            self.assertEqual(request["host_conditions_sha256"], preview["host_conditions_sha256"])
            self.assertFalse(preview["host_context_verified"])
            self.assertEqual(receipt["lane_receipts"][2]["status"], "NOT_RUN")
            self.assertEqual(receipt["merge_readiness"], "UNVERIFIED")
            for bad in (
                ("--collect-junit", "--skip-policy-preview-digest", "0" * 64,
                 "--skip-policy-condition", "runtime-unavailable=true"),
                ("--collect-junit", "--skip-policy-preview-digest", digest),
                flags + ("--skip-policy-condition", "runtime-unavailable=false"),
                flags[1:],
            ):
                rejected = run(*bad)
                self.assertNotEqual(rejected.returncode, 0, rejected.stderr)
                self.assertNotIn("lane_receipts", rejected.stdout)
            self.assertNotEqual(invoke("accepted-plan", *flags).returncode, 0)
            denied = run(*flags[:-1], "runtime-unavailable=false")
            self.assertEqual(denied.returncode, 1, denied.stderr)
            self.assertEqual(json.loads(denied.stdout)["lane_receipts"][1]["test_report"]
                             ["skip_policy_preview"]["status"], "SKIP_POLICY_REVIEW_REQUIRED")
            path.write_text(path.read_text() + "\n")
            git("add", ".github/ci-skip-policy.json")
            git("commit", "-qm", "candidate changes accepted policy")
            changed = dict(plan, head=git("rev-parse", "HEAD"))
            with self.assertRaisesRegex(ci.RouteError, "SKIP_POLICY_CHANGE_REQUIRES_REVIEW"):
                ci._load_skip_policy_review(root, changed, digest, ["runtime-unavailable=true"])

    @unittest.skipUnless(os.name == "posix", "POSIX report collection")
    def test_skip_review_request_survives_missing_report(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "repo"
            _, _, run, _, _ = self.fixture(root, behavior="junit-policy-missing")
            digest = ci.hashlib.sha256((root / ".github/ci-skip-policy.json").read_bytes()).hexdigest()
            p = run("--collect-junit", "--skip-policy-preview-digest", digest,
                    "--skip-policy-condition", "runtime-unavailable=true")
            self.assertEqual(p.returncode, 1, p.stderr)
            receipt = json.loads(p.stdout)
            self.assertEqual(receipt["skip_policy_review_request"]["status"], "NOT_EVALUATED")
            self.assertEqual(receipt["skip_policy_review_request"]["strict_report_status"], "TEST_REPORT_MISSING")
            self.assertEqual(receipt["skip_policy_review_request"]["accepted_policy_blob_sha256"], digest)
            self.assertNotIn("skip_policy_preview", receipt["lane_receipts"][1]["test_report"])
            self.assertEqual(receipt["lane_receipts"][2]["status"], "NOT_RUN")

    @unittest.skipUnless(os.name == "posix", "POSIX report collection")
    def test_policy_execution_opt_in_binds_recipe_and_retains_strict_evidence(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "repo"
            _, _, run, plan, _ = self.fixture(root, behavior="junit-policy-gate")
            digest = ci.hashlib.sha256((root / ".github/ci-skip-policy.json").read_bytes()).hexdigest()
            hashes = {name: ci.hashlib.sha256((ROOT / "scripts" / name).read_bytes()).hexdigest()
                      for name in ("ci-python-junit.py", "ci-pytest-strict.py", "ci-unittest-junit.py")}
            bundle = ci.hashlib.sha256(json.dumps(hashes, sort_keys=True, separators=(",", ":"),
                                                  ensure_ascii=True).encode("ascii")).hexdigest()
            flags = ["--collect-junit", "--skip-policy-preview-digest", digest,
                     "--skip-policy-condition", "runtime-unavailable=true",
                     "--allow-policy-skips", "--skip-policy-adapter-digest", bundle]
            review = ci._load_skip_policy_review(root, plan, digest, ["runtime-unavailable=true"])
            recipe = ci._policy_lane_recipe(root, plan, review, bundle)
            self.assertEqual(recipe["command"][:4],
                             [sys.executable, "-I", "-B", str(ROOT / "scripts/ci-python-junit.py")])
            with self.assertRaisesRegex(ci.RouteError, "ADAPTER_DIGEST_MISMATCH"):
                ci._policy_lane_recipe(root, plan, review, "0" * 64)
            import copy
            dynamic = copy.deepcopy(plan)
            lane = next(lane for lane in dynamic["lane_specs"] if lane["id"] == "unit")
            lane["command"] = ["python3", "scripts/ci-python-junit.py", "pytest-groups", "--reject-xpass",
                               "--accepted-base", "@accepted-base", "--group", "test_*probe.py"]
            self.assertIn(plan["base"], ci._policy_lane_recipe(root, dynamic, review, bundle)["command"])
            lane["command"].remove("--reject-xpass")
            with self.assertRaisesRegex(ci.RouteError, "STRICT_PYTEST_RECIPE"):
                ci._policy_lane_recipe(root, dynamic, review, bundle)
            original = ci._run_lane_with_junit
            def exercise(xml, exit_code=0, condition="true"):
                def collect(idx, total, lane, project, lock, report_root, *, skip_review=None):
                    if lane["id"] != "unit":
                        return original(idx, total, lane, project, lock, report_root, skip_review=skip_review)
                    self.assertEqual(lane["command"], recipe["command"])
                    with tempfile.TemporaryDirectory(dir=report_root) as temp:
                        (Path(temp) / "junit.xml").write_text(xml)
                        fd = os.open(temp, os.O_RDONLY | os.O_DIRECTORY)
                        try:
                            report = ci._read_collected_junit(fd, skip_review=skip_review,
                                                             command_exit_code=exit_code)
                        finally:
                            os.close(fd)
                    return {"exit_code": exit_code, "outcome": "FAILED", "duration_ms": 1}, report
                argv = [str(SCRIPT), "accepted-run", "--repo-root", str(root),
                        "--trusted-ref", "auto", "--head", plan["head"],
                        "--expect-plan-sha256", plan["plan_sha256"], "--runner-label", "ubuntu-latest",
                        *[("runtime-unavailable=" + condition) if flag == "runtime-unavailable=true" else flag
                          for flag in flags]]
                out = StringIO()
                with patch.object(sys, "argv", argv), patch.object(ci, "_run_lane_with_junit", side_effect=collect), redirect_stdout(out):
                    rc = ci.main()
                return rc, json.loads(out.getvalue())
            good = '<testcase classname="C" name="pass"/>'
            skip = '<testcase classname="C" name="optional"><skipped type="pytest.skip"/></testcase>'
            xml = "<testsuite>" + good + skip + "</testsuite>"
            rc, receipt = exercise(xml)
            self.assertEqual(rc, 0)
            self.assertEqual(receipt["reported_test_status"], "ALL_TEST_LANES_REPORT_POLICY_ACCEPTED")
            self.assertEqual(receipt["lane_receipts"][1]["test_report"]["status"], "PARTIAL_SKIP_REPORTED")
            self.assertEqual(receipt["lane_receipts"][1]["policy_gate_status"], "POLICY_PARTIAL_SKIP_ACCEPTED")
            self.assertEqual(receipt["lane_receipts"][2]["status"], "COMMAND_SEQUENCE_EXIT_ZERO")
            self.assertEqual(receipt["merge_readiness"], "UNVERIFIED")
            passed_xml = "<testsuite>" + good + '<testcase classname="C" name="optional"/>' + "</testsuite>"
            rc, all_pass = exercise(passed_xml, condition="false")
            self.assertEqual(rc, 0)
            self.assertEqual(all_pass["reported_test_status"], "ALL_TEST_LANES_REPORT_POLICY_ACCEPTED")
            self.assertEqual(all_pass["lane_receipts"][1]["policy_gate_status"], "POLICY_NONEMPTY_PASS_ACCEPTED")
            self.assertFalse(ci.successful_receipt_consistent(plan, receipt))
            self.assertFalse(ci.successful_receipt_consistent(plan, all_pass))
            expected = {"lane_id": "unit", "accepted_ref": plan["base"],
                        "accepted_policy_blob_sha256": digest, "adapter_bundle_sha256": bundle,
                        "policy_sha256": ci.hashlib.sha256(json.dumps(review["policy"], sort_keys=True,
                            separators=(",", ":"), ensure_ascii=True).encode("ascii")).hexdigest(),
                        "host_conditions_sha256": ci.hashlib.sha256(json.dumps(review["conditions"], sort_keys=True,
                            separators=(",", ":"), ensure_ascii=True).encode("ascii")).hexdigest()}
            self.assertTrue(ci.successful_receipt_consistent(plan, receipt, policy_expected=expected))
            passed_expected = dict(expected, host_conditions_sha256=ci.hashlib.sha256(json.dumps(
                {"runtime-unavailable": False}, sort_keys=True, separators=(",", ":"),
                ensure_ascii=True).encode("ascii")).hexdigest())
            self.assertTrue(ci.successful_receipt_consistent(plan, all_pass, policy_expected=passed_expected))
            self.assertFalse(ci.successful_receipt_consistent(plan, all_pass, policy_expected=expected))
            for field in ("accepted_policy_blob_sha256", "adapter_bundle_sha256",
                          "policy_sha256", "host_conditions_sha256"):
                self.assertFalse(ci.successful_receipt_consistent(
                    plan, receipt, policy_expected=dict(expected, **{field: "0" * 64})))
            for field, value in (("allowed_skip_count", 0), ("missing_policy_case_count", 1),
                                 ("unknown_condition_count", 1), ("report_sha256", "0" * 64),
                                 ("command_exit_code", False)):
                corrupted = copy.deepcopy(receipt)
                corrupted["lane_receipts"][1]["test_report"]["skip_policy_preview"][field] = value
                self.assertFalse(ci.successful_receipt_consistent(plan, corrupted, policy_expected=expected))

            corrupted = copy.deepcopy(receipt)
            corrupted["lane_receipts"][1]["test_report"]["skip_policy_preview"]["counts"]["passed"] = True
            self.assertFalse(ci.successful_receipt_consistent(plan, corrupted, policy_expected=expected))
            for bad_xml, code, condition in ((xml, 0, "false"), (xml, 1, "true"),
                    (xml.replace("pytest.skip", "pytest.xfail"), 0, "true"),
                    ("<testsuite>" + good + "</testsuite>", 0, "true"),
                    ("<testsuite>" + skip + "</testsuite>", 0, "true"),
                    ("<testsuite/>", 0, "true"),
                    (xml.replace('name="optional"', 'name="other"'), 0, "true")):
                with self.subTest(xml=bad_xml, code=code, condition=condition):
                    rc, blocked = exercise(bad_xml, code, condition)
                    self.assertEqual(rc, 1)
                    self.assertEqual(blocked["lane_receipts"][1]["policy_gate_status"], "POLICY_REVIEW_REQUIRED")
                    self.assertEqual(blocked["lane_receipts"][2]["status"], "NOT_RUN")
            original_bundle = ci._policy_adapter_bundle
            calls = []
            def changed_bundle(project, expected):
                calls.append(expected)
                if len(calls) == 3:
                    raise ci.RouteError("SKIP_GATE_ADAPTER_DIGEST_MISMATCH")
                return original_bundle(project, expected)
            with patch.object(ci, "_policy_adapter_bundle", side_effect=changed_bundle):
                rc, changed = exercise(xml)
            self.assertEqual(rc, 1)
            self.assertEqual(changed["lane_receipts"][1]["policy_gate_status"], "POLICY_REVIEW_REQUIRED")
            self.assertEqual(changed["lane_receipts"][1]["policy_adapter_diagnostic"],
                             "SKIP_GATE_ADAPTER_POST_EXECUTION_CHECK_FAILED")
            self.assertEqual(changed["lane_receipts"][2]["status"], "NOT_RUN")
            bad = run(*flags[:-1], "0" * 64)
            self.assertEqual(bad.returncode, 2)
            self.assertIn("ADAPTER_DIGEST_MISMATCH", bad.stderr)

    @unittest.skipUnless(os.name == "posix", "POSIX host pilot fixture")
    def test_macos_pilot_plan_and_explicit_execution_contract(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        host_spec = importlib.util.spec_from_file_location("eg_mac_host", SCRIPT.with_name("ci-host-macos.py"))
        host = importlib.util.module_from_spec(host_spec)
        host_spec.loader.exec_module(host)
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "repo"
            _, _, _, plan, _ = self.fixture(root, behavior="junit-pass")
            args = SimpleNamespace(governance_sha="a" * 40, default_branch="main",
                                   base=plan["base"], head=plan["head"], stage="ready",
                                   config_path=".github/ci-capabilities-v2.json",
                                   allow_inert_gitlink=[], policy_digest="", policy_adapter_digest="",
                                   policy_condition=[], execute=False, expect_plan_sha256="",
                                   expect_pilot_sha256="")
            # Exercise real Git plan and router subprocesses on the contract
            # runner; actual Darwin and venv checks are tested separately.
            runtime = {"runner_labels": ["ubuntu-latest"]}
            env = {k: os.environ[k] for k in ("PATH", "HOME") if k in os.environ}
            env["TMPDIR"] = d
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            with patch.object(host, "governance_checkout"):
                result, rc = host.run_pilot(args, root, ROOT, runtime, env)
                self.assertEqual(rc, 0)
                self.assertEqual(result["pilot_status"], "PLAN_REVIEW_ONLY")
                self.assertNotIn("command_receipt", result)
                self.assertEqual(result["plan"]["plan_sha256"], plan["plan_sha256"])
                args.execute = True
                args.expect_plan_sha256 = "0" * 64
                with self.assertRaisesRegex(host.HostError, "REVIEWED_PLAN_DIGEST"):
                    host.run_pilot(args, root, ROOT, runtime, env)
                args.expect_plan_sha256 = plan["plan_sha256"]
                with self.assertRaisesRegex(host.HostError, "REVIEWED_PILOT_DIGEST"):
                    host.run_pilot(args, root, ROOT, runtime, env)
                args.expect_pilot_sha256 = result["pilot_sha256"]
                with self.assertRaisesRegex(host.HostError, "REVIEWED_PILOT_DIGEST"):
                    host.run_pilot(args, root, ROOT, dict(runtime, pytest="8.4.0"), env)
                with self.assertRaisesRegex(host.HostError, "REVIEWED_PILOT_DIGEST"):
                    host.run_pilot(args, root, ROOT, runtime, dict(env, LANG="C"))
                result, rc = host.run_pilot(args, root, ROOT, runtime, env)
                self.assertEqual(rc, 0)
                self.assertTrue(result["receipt_consistent"])
                self.assertEqual(result["pilot_status"], "COMMANDS_REPORTED")
                self.assertEqual(result["merge_readiness"], "UNVERIFIED")
                with self.assertRaisesRegex(host.HostError, "LABEL_MISMATCH"):
                    host.run_pilot(args, root, ROOT, {"runner_labels": ["other"]}, env)

    def test_macos_rejects_retired_and_unapproved_catalog_paths(self):
        from types import SimpleNamespace
        host_spec = importlib.util.spec_from_file_location("eg_mac_host_paths", SCRIPT.with_name("ci-host-macos.py"))
        host = importlib.util.module_from_spec(host_spec)
        host_spec.loader.exec_module(host)
        self.assertEqual(host.ACCEPTED_CATALOG_PATHS, (".github/ci-capabilities-v2.json",))
        for path in (".github/ci-capabilities.json", ".github/ci-capabilities-v2.preview.json",
                     "unreviewed.json"):
            with self.subTest(path=path), self.assertRaisesRegex(host.HostError, "UNAPPROVED_CATALOG_PATH"):
                host.run_pilot(SimpleNamespace(config_path=path), ROOT, ROOT, {}, {})

    @unittest.skipUnless(os.name == "posix", "POSIX host contract fixture")
    def test_macos_formal_v2_catalog_executes_without_shadow_runtime(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        host_spec = importlib.util.spec_from_file_location("eg_mac_native", SCRIPT.with_name("ci-host-macos.py"))
        host = importlib.util.module_from_spec(host_spec)
        host_spec.loader.exec_module(host)
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "repo"
            _, _, _, plan, _ = self.fixture(root, behavior="junit-pass")
            path = ".github/ci-capabilities-v2.json"
            base, head = plan["base"], plan["head"]
            args = SimpleNamespace(governance_sha="a"*40, default_branch="main", base=base,
                                   head=head, stage="ready", config_path=path, allow_inert_gitlink=[],
                                   policy_digest="", policy_adapter_digest="", policy_condition=[],
                                   execute=False, expect_plan_sha256="", expect_pilot_sha256="")
            runtime = {"runner_labels": ["ubuntu-latest"]}
            env = {k: os.environ[k] for k in ("PATH", "HOME") if k in os.environ}
            env.update(TMPDIR=d, PYTHONDONTWRITEBYTECODE="1")
            original = host.load_module
            def load(path, name):
                self.assertNotEqual(path.name, "ci-host-shadow.py")
                return original(path, name)
            with patch.object(host, "governance_checkout"), patch.object(host, "load_module", side_effect=load):
                result, rc = host.run_pilot(args, root, ROOT, runtime, env)
                self.assertEqual(rc, 0)
                self.assertEqual(result["plan"]["config_path"], path)
                self.assertEqual(result["pilot_status"], "PLAN_REVIEW_ONLY")
                args.execute = True
                args.expect_plan_sha256 = result["plan"]["plan_sha256"]
                args.expect_pilot_sha256 = result["pilot_sha256"]
                result, rc = host.run_pilot(args, root, ROOT, runtime, env)
                self.assertEqual(rc, 0)
                self.assertTrue(result["receipt_consistent"])
                self.assertEqual(result["command_receipt"]["reported_test_status"],
                                 "ALL_TEST_LANES_REPORT_NONEMPTY_PASS")
                self.assertEqual(result["merge_readiness"], "UNVERIFIED")

    def test_macos_host_preflight_and_environment_boundaries(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        host_spec = importlib.util.spec_from_file_location("eg_mac_host", SCRIPT.with_name("ci-host-macos.py"))
        host = importlib.util.module_from_spec(host_spec)
        host_spec.loader.exec_module(host)
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            project, governance, runner_temp = (root / name for name in ("project", "governance", "temp"))
            for directory in (project, governance, runner_temp):
                directory.mkdir()
            prefix = runner_temp / "venv"
            (prefix / "bin").mkdir(parents=True)
            cfg = prefix / "pyvenv.cfg"
            cfg.write_text("include-system-site-packages = false\n")
            dist = SimpleNamespace(version="9.0.2", locate_file=lambda _: prefix / "lib")
            labels = ["self-hosted", "macOS", "ARM64", "shared"]
            with patch.object(host.platform, "system", return_value="Darwin"), \
                    patch.object(host.platform, "machine", return_value="arm64"), \
                    patch.object(host.sys, "flags", SimpleNamespace(isolated=1)), \
                    patch.object(host.sys, "dont_write_bytecode", True), \
                    patch.object(host.sys, "prefix", str(prefix)), \
                    patch.object(host.sys, "base_prefix", "/external/python"), \
                    patch.object(host.sys, "executable", str(prefix / "bin/python")), \
                    patch.object(host.importlib.metadata, "distribution", return_value=dist), \
                    patch.object(host.platform, "python_version", return_value="3.12.0"):
                runtime = host.runtime_preflight(project, governance, runner_temp, labels)
                self.assertTrue(runtime["external_venv"])
                self.assertFalse(runtime["runner_identity_verified"])
                with self.assertRaisesRegex(host.HostError, "INVALID_DECLARED_LABELS"):
                    host.runtime_preflight(project, governance, runner_temp, labels[:-1])
                with patch.object(host.platform, "machine", return_value="x86_64"):
                    with self.assertRaisesRegex(host.HostError, "NATIVE_ARM64"):
                        host.runtime_preflight(project, governance, runner_temp, labels)
                cfg.write_text("include-system-site-packages = true\n")
                with self.assertRaisesRegex(host.HostError, "SYSTEM_SITE_PACKAGES"):
                    host.runtime_preflight(project, governance, runner_temp, labels)
            env = host.child_environment({"PATH": "/usr/bin:/bin", "HOME": "/home/test",
                                          "GH_TOKEN": "test", "GITHUB_OUTPUT": "test",
                                          "PYTEST_ADDOPTS": "-k narrow", "PYTHONPATH": "test"},
                                         project, governance, runner_temp)
            for key in ("GH_TOKEN", "GITHUB_OUTPUT", "PYTEST_ADDOPTS", "PYTHONPATH"):
                self.assertNotIn(key, env)
            self.assertEqual(env["TMPDIR"], str(runner_temp))
            with self.assertRaisesRegex(host.HostError, "UNSAFE_PATH"):
                host.child_environment({"PATH": ".:/usr/bin"}, project, governance, runner_temp)
            with self.assertRaisesRegex(host.HostError, "UNSAFE_PATH"):
                host.child_environment({"PATH": str(project)}, project, governance, runner_temp)

    def test_v2_success_requires_per_lane_report_consistency(self):
        import copy
        plan = {"selected_lane_ids": ["lint", "unit", "integration"],
                "lane_specs": [{"id": "lint", "tier": "V0"}, {"id": "unit", "tier": "V1"},
                               {"id": "integration", "tier": "V2"}]}
        rows = [{"id": lane["id"], "tier": lane["tier"], "status": "COMMAND_SEQUENCE_EXIT_ZERO",
                 "command_exit_code": 0, "test_report": {
                     "status": "V0_NONTEST_COMMAND" if lane["tier"] == "V0" else "NONEMPTY_PASS_REPORTED",
                     "counts": None if lane["tier"] == "V0" else
                         {"tests": 1, "passed": 1, "failures": 0, "errors": 0, "skipped": 0},
                     "report_sha256": None if lane["tier"] == "V0" else str(i)*64}}
                for i, lane in enumerate(plan["lane_specs"])]
        receipt = {"lane_receipts": rows, "retained_lane_ids": plan["selected_lane_ids"],
                   "pruned_lane_ids": [], "checkout_git_boundary_checks_passed": True,
                   "stop_reason": None, "report_collection_requested": True,
                   "command_status": "ALL_SELECTED_COMMANDS_EXIT_ZERO",
                   "reported_test_status": "ALL_TEST_LANES_REPORT_NONEMPTY_PASS",
                   "test_report_collected": True}
        self.assertTrue(ci.successful_receipt_consistent(plan, receipt))
        for key, value in (("reported_test_status", "NO_TEST_LANES_SELECTED"),
                           ("retained_lane_ids", []), ("stop_reason", "failure"),
                           ("report_collection_requested", False), ("test_report_collected", False),
                           ("test_report_collected", "true"), ("lane_receipts", [None])):
            with self.subTest(key=key):
                bad = copy.deepcopy(receipt)
                bad[key] = value
                self.assertFalse(ci.successful_receipt_consistent(plan, bad))
        for key, value in (("tier", "V0"), ("status", "NOT_RUN"),
                           ("command_exit_code", False), ("test_report", None)):
            with self.subTest(row_key=key):
                bad = copy.deepcopy(receipt)
                bad["lane_receipts"][1][key] = value
                self.assertFalse(ci.successful_receipt_consistent(plan, bad))
        for key, value in (("status", "PARTIAL_SKIP_REPORTED"), ("counts", None),
                           ("counts", {"tests": 0, "passed": 0, "failures": 0, "errors": 0, "skipped": 0}),
                           ("counts", {"tests": 2, "passed": 1, "failures": 0, "errors": 0, "skipped": 1}),
                           ("report_sha256", "2"*64), ("report_sha256", "invalid")):
            with self.subTest(report_key=key, value=value):
                bad = copy.deepcopy(receipt)
                bad["lane_receipts"][1]["test_report"][key] = value
                self.assertFalse(ci.successful_receipt_consistent(plan, bad))
        for selected in ([], ["lint"]):
            with self.subTest(non_test=selected):
                no_tests = copy.deepcopy(receipt)
                no_tests.update(lane_receipts=rows[:len(selected)], retained_lane_ids=selected,
                                command_status="ALL_SELECTED_COMMANDS_EXIT_ZERO" if selected else "NO_SELECTED_LANES",
                                reported_test_status="NO_TEST_LANES_SELECTED", test_report_collected=False)
                self.assertTrue(ci.successful_receipt_consistent(
                    {"selected_lane_ids": selected, "lane_specs": plan["lane_specs"][:len(selected)]}, no_tests))

    def test_real_macos_probe_fixture_has_accepted_plan_and_policy_recipe(self):
        probe_spec = importlib.util.spec_from_file_location(
            "eg_macos_probe", ROOT / "scripts/ci-macos-host-probe.py")
        probe = importlib.util.module_from_spec(probe_spec)
        probe_spec.loader.exec_module(probe)
        bundle = probe.digest({name: ci.hashlib.sha256((ROOT / "scripts" / name).read_bytes()).hexdigest()
                               for name in probe.ADAPTERS})
        with tempfile.TemporaryDirectory() as d:
            for recipe in ("formal", "explicit", "dynamic"):
                with self.subTest(recipe=recipe):
                    project = (Path(d) / recipe).resolve()
                    project.mkdir()
                    base, head, policy = probe.fixture(project, recipe)
                    config_path = ".github/ci-capabilities-v2.json"
                    proc = subprocess.run([sys.executable, "-I", "-B", str(SCRIPT), "accepted-plan",
                        "--repo-root", str(project), "--trusted-ref", "auto", "--default-branch", "main",
                        "--base", base, "--head", head, "--stage", "ready", "--config-path", config_path],
                        capture_output=True, text=True)
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    plan = json.loads(proc.stdout)
                    self.assertEqual(plan["selected_lane_ids"], ["unit"])
                    self.assertEqual(plan["plan_status"], "READY_FOR_HOST_REVIEW")
                    self.assertEqual(ci._verify_accepted_checkout(project, plan), project)
                    self.assertEqual(plan["config_path"], config_path)
                    if recipe == "formal":
                        self.assertIsNone(policy)
                        self.assertFalse((project / ".github/ci-skip-policy.json").exists())
                        self.assertNotIn("pytest.mark.skip", (project / "tests/test_probe.py").read_text())
                        continue
                    review = ci._load_skip_policy_review(project, plan, policy, ["fixture-runtime-unavailable=true"])
                    lane = ci._policy_lane_recipe(project, plan, review, bundle)
                    self.assertEqual(lane["command"][:4],
                                     [sys.executable, "-I", "-B", str(ROOT / "scripts/ci-python-junit.py")])
                    if recipe == "dynamic":
                        self.assertIn(base, lane["command"])
                        self.assertNotIn("@accepted-base", lane["command"])

class UnittestReportAdapterTests(unittest.TestCase):
    def test_unittest_adapter_full_discovery_collects_multiple_suites(self):
        wrapper = ROOT / "scripts/ci-unittest-junit.py"
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "tests").mkdir()
            for name in ("test_alpha.py", "test_beta.py"):
                (root / "tests" / name).write_text(
                    "import unittest\nclass Example(unittest.TestCase):\n"
                    "    def test_ok(self): self.assertTrue(True)\n")
            report = root / "report.xml"
            proc = subprocess.run([sys.executable, "-B", str(wrapper), "--pattern", "test_*.py"],
                                  cwd=root, env=dict(os.environ, EG_CI_JUNIT_PATH=str(report)),
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            counts, _ = ci._junit_counts(report.read_text())
            self.assertEqual(counts["tests"], 2)
            self.assertEqual(counts["passed"], 2)

    def test_unittest_adapter_reports_observed_cases_without_false_pass(self):
        wrapper = ROOT / "scripts/ci-unittest-junit.py"
        cases = [
            ("def test_ok(self):\n        self.assertTrue(True)\n", 0, {"passed": 1}),
            ("def test_fail(self):\n        self.fail('failure')\n", 1, {"failures": 1}),
            ("def test_error(self):\n        raise RuntimeError('error')\n", 1, {"errors": 1}),
            ("def test_skip(self):\n        self.skipTest('skip')\n", 1, {"skipped": 1}),
            ("def test_sub(self):\n        for i in range(3):\n            with self.subTest(i=i):\n                self.assertTrue(i == 0)\n", 1, {"failures": 1}),
            ("def test_sub(self):\n        for i in range(3):\n            with self.subTest(i=i):\n                self.assertTrue(i >= 0)\n", 0, {"passed": 1}),
        ]
        for method, expected, fields in cases:
            with self.subTest(method=method), tempfile.TemporaryDirectory() as d:
                root = Path(d)
                (root / "tests").mkdir()
                (root / "tests/test_ci_router_unit.py").write_text("import unittest\nclass Example(unittest.TestCase):\n    "+method)
                report = root / "report.xml"
                proc = subprocess.run([sys.executable, "-B", str(wrapper), "--pattern", "test_ci_router_unit.py"],
                                      cwd=root, env=dict(os.environ, EG_CI_JUNIT_PATH=str(report)),
                                      capture_output=True, text=True)
                self.assertEqual(proc.returncode, expected, proc.stderr)
                counts, _ = ci._junit_counts(report.read_text())
                self.assertEqual(counts["tests"], 1)
                for key, value in fields.items():
                    self.assertEqual(counts[key], value)
                old = report.read_bytes()
                again = subprocess.run([sys.executable, "-B", str(wrapper), "--pattern", "test_ci_router_unit.py"],
                                      cwd=root, env=dict(os.environ, EG_CI_JUNIT_PATH=str(report)),
                                      capture_output=True, text=True)
                self.assertNotEqual(again.returncode, 0)
                self.assertEqual(report.read_bytes(), old)

class PythonReportAdapterTests(unittest.TestCase):
    def test_generic_unittest_report_preserves_outcomes_and_rejects_stale_paths(self):
        script = ROOT / "scripts/ci-python-junit.py"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / "project"
            tests = project / "tests"
            tests.mkdir(parents=True)
            (project / "helper.py").write_text("VALUE = 1\n")
            report_dir = root / "reports"
            report_dir.mkdir()
            report = report_dir / "junit.xml"
            def invoke(*args, destination=report):
                return subprocess.run([sys.executable, "-B", str(script), *args],
                                      cwd=project, env=dict(os.environ, EG_CI_JUNIT_PATH=str(destination)),
                                      capture_output=True, text=True)
            (tests / "test_example.py").write_text(
                "import unittest\nfrom helper import VALUE\n"
                "class T(unittest.TestCase):\n def test_pass(self): self.assertEqual(VALUE, 1)\n")
            p = invoke("unittest", "--pattern", "test_example.py")
            self.assertEqual(p.returncode, 0, p.stderr)
            counts, _ = ci._junit_counts(report.read_text())
            self.assertEqual(counts, {"tests": 1, "passed": 1, "failures": 0, "errors": 0, "skipped": 0})
            original = report.read_bytes()
            self.assertEqual(invoke("unittest", "--pattern", "test_example.py").returncode, 2)
            self.assertEqual(report.read_bytes(), original)
            report.unlink()
            (tests / "test_example.py").write_text(
                "import unittest\nclass T(unittest.TestCase):\n"
                " def test_pass(self): pass\n @unittest.skip('conditional')\n def test_skip(self): pass\n"
                " def test_fail(self): self.fail('fixture')\n")
            p = invoke("unittest", "--pattern", "test_example.py")
            self.assertEqual(p.returncode, 1, p.stderr)
            counts, _ = ci._junit_counts(report.read_text())
            self.assertEqual(counts, {"tests": 3, "passed": 1, "failures": 1, "errors": 0, "skipped": 1})
            report.unlink()
            self.assertEqual(invoke("unittest", "--pattern", "test_missing.py").returncode, 1)
            self.assertEqual(ci._junit_counts(report.read_text())[0]["tests"], 0)
            report.unlink()
            for pattern in ("../test_*.py", "*", "test_?.py"):
                self.assertEqual(invoke("unittest", "--pattern", pattern).returncode, 2)
                self.assertFalse(report.exists())
            self.assertEqual(invoke("unittest", "--pattern", "test_example.py",
                                    destination=project / "junit.xml").returncode, 2)
            self.assertFalse((project / "junit.xml").exists())

    def test_pytest_adapter_bounded_argument_and_report_transport(self):
        # Use a synthetic module to exercise the exact argv and report transport
        # without adding pytest as a dependency of Governance self CI. Real
        # pytest/plugin compatibility is a separate downstream acceptance.
        script = ROOT / "scripts/ci-python-junit.py"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / "project"
            tests = project / "tests"
            tests.mkdir(parents=True)
            (tests / "test_one.py").write_text("def test_one(): pass\n")
            # Exercise the compatibility entry point's real call into pytest
            # without requiring an installed pytest in Governance self CI.
            (project / "_pytest").mkdir()
            (project / "_pytest" / "__init__.py").write_text("")
            (project / "pytest.py").write_text(
                "from pathlib import Path\n"
                "def hookimpl(**kw): return lambda fn: fn\n"
                "def main(args, *, plugins):\n"
                " assert len(plugins)==1\n"
                " assert args[:3]==['-q','-p','no:cacheprovider']\n"
                " assert args[3]=='--junitxml' and args[5:]==['--','tests/test_one.py']\n"
                " Path(args[4]).write_text('<testsuite tests=\"1\"><testcase name=\"test_one\"/></testsuite>')\n"
                " return 0\n")
            report_dir = root / "reports"
            report_dir.mkdir()
            report = report_dir / "junit.xml"
            def invoke(*files):
                return subprocess.run([sys.executable, "-B", str(script), "pytest", *files],
                                      cwd=project, env=dict(os.environ, EG_CI_JUNIT_PATH=str(report)),
                                      capture_output=True, text=True)
            for files in (("tests/../test_one.py",), ("tests/test_missing.py",),
                          ("tests/test_one.py", "tests/test_one.py"), ("--junitxml=other",)):
                self.assertNotEqual(invoke(*files).returncode, 0)
                self.assertFalse(report.exists())
            p = invoke("tests/test_one.py")
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(ci._junit_counts(report.read_text())[0]["passed"], 1)
            self.assertEqual(sorted(p.name for p in report_dir.iterdir()), ["junit.xml"])

    def test_dynamic_pytest_groups_match_committed_inventory(self):
        script = ROOT / "scripts/ci-python-junit.py"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / "project"
            tests = project / "tests"
            examples = project / "examples"
            tests.mkdir(parents=True)
            examples.mkdir()
            names = ["test_bridge.py", "test_remotion.py", "test_remotion_bridge.py"]
            for name in names + ["test_unrelated.py"]:
                (tests / name).write_text("def test_one(): pass\n")
            (examples / "one.json").write_text("{}")
            (project / "_pytest").mkdir()
            (project / "_pytest" / "__init__.py").write_text("")
            (project / "pytest.py").write_text(
                "from pathlib import Path\n"
                "def hookimpl(**kw): return lambda fn: fn\n"
                "def main(args, *, plugins):\n"
                " assert len(plugins)==1\n"
                " assert args[:3]==['-q','-p','no:cacheprovider']\n"
                " expected=['tests/test_bridge.py','tests/test_remotion.py','tests/test_remotion_bridge.py']\n"
                " if Path('tests/test_new_bridge.py').is_file(): expected.append('tests/test_new_bridge.py')\n"
                " assert args[5:]==['--',*sorted(expected)]\n"
                " Path(args[4]).write_text('<testsuite tests=\"1\"><testcase name=\"one\"/></testsuite>')\n"
                " return 0\n")
            def git(*args):
                subprocess.run(["git", *args], cwd=project, check=True, capture_output=True)
            git("init", "-q")
            git("add", ".")
            git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                "commit", "-qm", "fixture")
            accepted = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=project, text=True).strip()
            reports = root / "reports"
            reports.mkdir()
            report = reports / "junit.xml"
            groups = ("--group", "test_*remotion*.py", "--group", "test_*bridge*.py",
                      "--validate-json-examples")
            def invoke(*args, base=accepted):
                return subprocess.run([sys.executable, "-B", str(script), "pytest-groups",
                                       "--accepted-base", base, *args],
                                      cwd=project, env=dict(os.environ, EG_CI_JUNIT_PATH=str(report)),
                                      capture_output=True, text=True)
            for args in (("--group", "../test_*.py"), ("--group", "test_*absent*.py"),
                         ("--group", "test_*bridge*.py", "--group", "test_*bridge*.py")):
                self.assertNotEqual(invoke(*args).returncode, 0)
                self.assertFalse(report.exists())
            for bad_base in ("HEAD", "0" * 40):
                self.assertEqual(invoke(*groups, base=bad_base).returncode, 2)
                self.assertFalse(report.exists())
            extra = tests / "test_untracked_bridge.py"
            extra.write_text("pass")
            self.assertNotEqual(invoke(*groups).returncode, 0)
            self.assertFalse(report.exists())
            extra.unlink()
            (examples / "one.json").write_text("{")
            self.assertNotEqual(invoke(*groups).returncode, 0)
            self.assertFalse(report.exists())
            (examples / "one.json").write_text("{}")
            missing = tests / "test_bridge.py"
            missing.unlink()
            self.assertNotEqual(invoke(*groups).returncode, 0)
            self.assertFalse(report.exists())
            missing.symlink_to("test_remotion.py")
            self.assertNotEqual(invoke(*groups).returncode, 0)
            self.assertFalse(report.exists())
            missing.unlink()
            missing.write_text("def test_one(): pass\n")
            p = invoke(*groups)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(ci._junit_counts(report.read_text())[0]["passed"], 1)
            self.assertEqual(sorted(p.name for p in reports.iterdir()), ["junit.xml"])
            report.unlink()
            (tests / "test_new_bridge.py").write_text("def test_new(): pass\n")
            git("add", "tests/test_new_bridge.py")
            git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                "commit", "-qm", "add matching candidate test")
            p = invoke(*groups)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn("tests/test_new_bridge.py", p.stderr)
            self.assertEqual(ci._junit_counts(report.read_text())[0]["passed"], 1)
            report.unlink()
            git("rm", "tests/test_bridge.py")
            git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                "commit", "-qm", "remove one accepted test while both groups remain nonempty")
            p = invoke(*groups)
            self.assertEqual(p.returncode, 2, p.stderr)
            self.assertIn("accepted dynamic inventory removed or renamed", p.stderr)
            self.assertFalse(report.exists())
            git("checkout", "--detach", accepted)
            git("rm", "examples/one.json")
            examples.mkdir(exist_ok=True)
            (examples / "two.json").write_text("{}")
            git("add", "examples/two.json")
            git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                "commit", "-qm", "replace accepted example")
            p = invoke(*groups)
            self.assertEqual(p.returncode, 2, p.stderr)
            self.assertIn("accepted dynamic inventory removed or renamed", p.stderr)
            self.assertFalse(report.exists())

if __name__ == "__main__":
    unittest.main()
