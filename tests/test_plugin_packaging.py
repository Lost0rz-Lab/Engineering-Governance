"""Packaging tests for deterministic, symlink-safe multi-host plugin archives."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGER = ROOT / "scripts/package-plugin.py"

EXPECTED_SKILLS = (
    "engineering-workflow",
    "ci-governance",
    "ui-design",
    "architecture",
    "incident-doctor",
    "evidence-audit",
    "codebase-context",
)

DESIGN_MODULES = (
    "anthropic",
    "shadcn-admin",
    "awesome-design-md",
    "microsoft",
)


class PluginPackagingTests(unittest.TestCase):
    def test_package_plugin_archive_determinism_permissions_and_stage_dir(self):
        pkg_meta = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))
        version = pkg_meta["version"]
        fake_sha = "a" * 40
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            out1 = tmp_path / "out1"
            out2 = tmp_path / "out2"
            stage_dir = tmp_path / "staged" / "engineering-governance"

            proc1 = subprocess.run(
                [
                    sys.executable,
                    str(PACKAGER),
                    "--repo-root",
                    str(ROOT),
                    "--output-dir",
                    str(out1),
                    "--stage-dir",
                    str(stage_dir),
                    "--source-sha",
                    fake_sha,
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc1.returncode, 0, proc1.stderr)
            self.assertIn("WEB_PREVIEW_PACKAGE=", proc1.stdout)
            self.assertIn(f"WEB_PREVIEW_SOURCE_SHA={fake_sha}", proc1.stdout)

            proc2 = subprocess.run(
                [
                    sys.executable,
                    str(PACKAGER),
                    "--repo-root",
                    str(ROOT),
                    "--output-dir",
                    str(out2),
                    "--source-sha",
                    fake_sha,
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc2.returncode, 0, proc2.stderr)

            zip1 = out1 / f"engineering-governance-web-preview-{version}-{fake_sha[:12]}.zip"
            zip2 = out2 / f"engineering-governance-web-preview-{version}-{fake_sha[:12]}.zip"
            self.assertTrue(zip1.is_file())
            self.assertEqual(
                hashlib.sha256(zip1.read_bytes()).hexdigest(),
                hashlib.sha256(zip2.read_bytes()).hexdigest(),
                "Zip archive must be deterministic for the same source SHA",
            )

            with zipfile.ZipFile(zip1, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("plugin.json", names)
                self.assertIn(".codex-plugin/plugin.json", names)
                self.assertIn(".claude-plugin/plugin.json", names)
                self.assertIn("rules/AGENTS.md", names)
                self.assertIn("PREVIEW_SOURCE_SHA.txt", names)
                self.assertIn("skills/ci-governance/scripts/ci-router.py", names)
                host_scripts = (
                    "skills/ci-governance/scripts/ci-host-v2.py",
                    "skills/ci-governance/scripts/ci-host-macos.py",
                )
                adapters = (
                    ("scripts/ci-python-junit.py", "skills/ci-governance/scripts/ci-python-junit.py"),
                    ("scripts/ci-unittest-junit.py", "skills/ci-governance/scripts/ci-unittest-junit.py"),
                    ("scripts/ci-pytest-strict.py", "skills/ci-governance/scripts/ci-pytest-strict.py"),
                )
                for host_script in host_scripts:
                    self.assertNotIn(host_script, names)
                    self.assertFalse((stage_dir / host_script).exists())
                for source_rel, archive_rel in adapters:
                    self.assertIn(archive_rel, names)
                    expected_bytes = (ROOT / source_rel).read_bytes()
                    self.assertEqual(zf.read(archive_rel), expected_bytes)
                    mode = (zf.getinfo(archive_rel).external_attr >> 16) & 0o777
                    self.assertEqual(mode, 0o755, f"{archive_rel} expected mode 0755")
                    staged = stage_dir / archive_rel
                    self.assertEqual(staged.read_bytes(), expected_bytes)
                    self.assertEqual(staged.stat().st_mode & 0o777, 0o755)
                private_markers = (
                    b"123608299", b"1252486184", b"1456302039", b"1308247585", b"1187867245",
                    b"Merloom", b"VideoWorkflowLab", b"LibreTV", b"VoxCPM", b"FloatTabs",
                    b"macmini-shared", b"CI-Trusted", b"ci-host-macos.py", b"ci-host-v2.py",
                )
                private_patterns = (
                    re.compile(rb"Lost0rz-Lab/(?!Engineering-Governance\b)"),
                    re.compile(rb"/actions/runs/[0-9]+"),
                    re.compile(rb"/Users/"),
                    re.compile(rb"/Volumes/"),
                    re.compile(rb"/opt/homebrew/"),
                )
                for name in names:
                    payload = zf.read(name)
                    self.assertFalse(any(marker in payload for marker in private_markers),
                                     f"Private host data leaked in {name}")
                    for pattern in private_patterns:
                        self.assertIsNone(pattern.search(payload),
                                          f"Private portability pattern {pattern.pattern!r} leaked in {name}")

                for name in (
                    "plugin.json",
                    ".codex-plugin/plugin.json",
                    ".claude-plugin/plugin.json",
                    "rules/AGENTS.md",
                    "PREVIEW_SOURCE_SHA.txt",
                ):
                    mode = (zf.getinfo(name).external_attr >> 16) & 0o777
                    self.assertEqual(mode, 0o644, f"{name} expected mode 0644, got {oct(mode)}")

                router_mode = (
                    zf.getinfo("skills/ci-governance/scripts/ci-router.py").external_attr >> 16
                ) & 0o777
                self.assertEqual(router_mode, 0o755)

                for skill in EXPECTED_SKILLS:
                    self.assertIn(f"skills/{skill}/SKILL.md", names)
                for mod in DESIGN_MODULES:
                    self.assertIn(f"skills/ui-design/references/{mod}/LICENSE.txt", names)
                    self.assertIn(f"skills/ui-design/references/{mod}/PROVENANCE.md", names)

                for forbidden_prefix in ("archive/", "tests/", "references/"):
                    self.assertFalse(
                        any(n.startswith(forbidden_prefix) for n in names),
                        f"Unexpected non-runtime prefix {forbidden_prefix} in {names}",
                    )
                for forbidden_name in (
                    "verification-plan.py",
                    "test_ci_router_unit.py",
                    "test_ci_router_integration.py",
                    "ci_router_test_helpers.py",
                    "test_workflow_contracts.py",
                    "test_plugin_packaging.py",
                ):
                    self.assertFalse(
                        any(forbidden_name in n for n in names),
                        f"Unexpected test/legacy script {forbidden_name} in zip",
                    )
                self.assertFalse(any("__pycache__" in n or n.endswith(".pyc") for n in names))

                codex = json.loads(zf.read(".codex-plugin/plugin.json").decode("utf-8"))
                claude = json.loads(zf.read(".claude-plugin/plugin.json").decode("utf-8"))
                self.assertEqual(codex["version"], version)
                self.assertEqual(codex["skills"], "./skills")
                self.assertEqual(claude["name"], "engineering-governance")
                self.assertEqual(claude["version"], version)
                self.assertEqual(zf.read("PREVIEW_SOURCE_SHA.txt").decode("utf-8").strip(), fake_sha)

            self.assertTrue((stage_dir / "plugin.json").is_file())
            self.assertTrue((stage_dir / "rules/AGENTS.md").is_file())
            self.assertTrue((stage_dir / ".codex-plugin/plugin.json").is_file())
            self.assertTrue((stage_dir / ".claude-plugin/plugin.json").is_file())
            self.assertTrue((stage_dir / "skills/ci-governance/scripts/ci-router.py").is_file())
            self.assertFalse((stage_dir / "tests").exists())
            self.assertFalse((stage_dir / "archive").exists())

            # Exercise the exact archive validator used by the shared updater.
            updater_spec = importlib.util.spec_from_file_location(
                "eg_plugin_update", ROOT / "scripts/plugin-update.py"
            )
            updater = importlib.util.module_from_spec(updater_spec)
            updater_spec.loader.exec_module(updater)
            identity = {
                "digest": hashlib.sha256(zip1.read_bytes()).hexdigest(),
                "tag": f"v{version}",
                "sha": fake_sha,
            }
            updated_files = updater.archive_files(zip1, identity)
            self.assertEqual(set(updated_files), names)

    def test_package_plugin_rejects_symlinks_inside_skills(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            shutil.copy2(ROOT / "plugin.json", repo / "plugin.json")
            shutil.copytree(ROOT / "rules", repo / "rules")
            shutil.copytree(ROOT / "skills", repo / "skills")
            outside = Path(tmp) / "secret.txt"
            outside.write_text("SECRET", encoding="utf-8")
            (repo / "skills/ci-governance/leak.txt").symlink_to(outside)

            proc = subprocess.run(
                [
                    sys.executable,
                    str(PACKAGER),
                    "--repo-root",
                    str(repo),
                    "--output-dir",
                    str(Path(tmp) / "out"),
                    "--source-sha",
                    "b" * 40,
                ],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("Symlink forbidden", proc.stderr)

    def test_package_plugin_rejects_symlinked_portable_adapter(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            shutil.copy2(ROOT / "plugin.json", repo / "plugin.json")
            shutil.copytree(ROOT / "rules", repo / "rules")
            shutil.copytree(ROOT / "skills", repo / "skills")
            shutil.copytree(ROOT / "scripts", repo / "scripts")
            adapter = repo / "scripts/ci-python-junit.py"
            target = Path(tmp) / "outside.py"
            target.write_text("print('outside')\n", encoding="utf-8")
            adapter.unlink()
            adapter.symlink_to(target)

            proc = subprocess.run(
                [sys.executable, str(PACKAGER), "--repo-root", str(repo),
                 "--output-dir", str(Path(tmp) / "out"), "--source-sha", "c" * 40],
                capture_output=True, text=True,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("Symlink forbidden", proc.stderr)

    def test_package_plugin_stage_dir_rejects_unsafe_targets(self):
        packager_mod = self._load_packager()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            unrelated = tmp_path / "unrelated_plugins"
            unrelated.mkdir()
            (unrelated / "other-plugin.txt").write_text("keep me", encoding="utf-8")

            git_repo = tmp_path / "other_git_repo"
            git_repo.mkdir()
            (git_repo / ".git").mkdir()

            for unsafe in (ROOT, tmp_path, unrelated, git_repo):
                with self.subTest(unsafe=unsafe):
                    with self.assertRaises(ValueError):
                        packager_mod.package_plugin(
                            ROOT, stage_dir=unsafe, source_sha="c" * 40
                        )
            self.assertEqual((unrelated / "other-plugin.txt").read_text(encoding="utf-8"), "keep me")

            # Existing empty or previously staged engineering-governance dir may be refreshed safely.
            staged = tmp_path / "staged" / "engineering-governance"
            packager_mod.package_plugin(ROOT, stage_dir=staged, source_sha="c" * 40)
            packager_mod.package_plugin(ROOT, stage_dir=staged, source_sha="d" * 40)
            self.assertEqual((staged / "PREVIEW_SOURCE_SHA.txt").read_text(encoding="utf-8").strip(), "d" * 40)

    def test_sync_marketplace_updates_ref_without_writing_dist(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            (repo / ".agents" / "plugins").mkdir(parents=True)
            shutil.copy2(ROOT / ".agents" / "plugins" / "marketplace.json", repo / ".agents" / "plugins" / "marketplace.json")
            target_sha = "e" * 40
            proc = subprocess.run(
                [sys.executable, str(PACKAGER), "--repo-root", str(repo),
                 "--sync-marketplace", "--source-sha", target_sha],
                capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn(f"MARKETPLACE_SYNCED_REF={target_sha}", proc.stdout)
            self.assertFalse((repo / "dist").exists())
            updated = json.loads((repo / ".agents" / "plugins" / "marketplace.json").read_text(encoding="utf-8"))
            self.assertEqual(updated["plugins"][0]["source"]["ref"], target_sha)

    @staticmethod
    def _load_packager():
        import importlib.util
        spec = importlib.util.spec_from_file_location("eg_packager", PACKAGER)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod



class SharedUpdateTests(unittest.TestCase):
    def test_install_status_rollback_and_drift(self):
        import importlib.util
        from unittest.mock import patch
        spec = importlib.util.spec_from_file_location("eg_update", ROOT / "scripts/plugin-update.py")
        updater = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(updater)
        with tempfile.TemporaryDirectory() as tmp:
            # macOS /var and /private/var aliases must behave identically.
            # Exercise a real symlinked parent on Linux CI as well.
            canonical_parent = Path(tmp).resolve() / "real-parent"
            canonical_parent.mkdir()
            alias = Path(tmp) / "alias-parent"
            alias.symlink_to(canonical_parent, target_is_directory=True)
            root = alias / "managed"
            artifacts = Path(tmp) / "artifacts"
            artifacts.mkdir()
            identities = []
            for version, source in (("0.13.0", "a" * 40), ("0.13.1", "b" * 40)):
                name = f"engineering-governance-web-preview-{version}-{source[:12]}.zip"
                archive = artifacts / name
                with zipfile.ZipFile(archive, "w") as z:
                    for manifest in updater.MANIFESTS:
                        z.writestr(manifest, json.dumps({"name": "engineering-governance", "version": version}))
                    z.writestr("PREVIEW_SOURCE_SHA.txt", source + "\n")
                    z.writestr("rules/AGENTS.md", "rules")
                    for domain in updater.DOMAINS:
                        z.writestr(f"skills/{domain}/SKILL.md", domain)
                identities.append({"tag": "v" + version, "sha": source, "name": name,
                                   "digest": hashlib.sha256(archive.read_bytes()).hexdigest()})
            def fake_gh(*args):
                name = args[args.index("--pattern") + 1]
                dest = Path(args[args.index("--dir") + 1])
                shutil.copy2(artifacts / name, dest / name)
                return ""
            with patch.object(updater, "gh", side_effect=fake_gh):
                old = updater.install(root, identities[0])
                new = updater.install(root, identities[1])
                self.assertEqual(new, canonical_parent / "managed" / "releases" / "v0.13.1" / "engineering-governance")
                self.assertEqual((root / "current").resolve(), new)
                self.assertEqual(updater.install(root, identities[1]), new)
                with patch.object(updater, "release", side_effect=lambda tag=None:
                                  identities[1] if tag is None or tag == identities[1]["tag"] else identities[0]), \
                     patch.object(updater, "gh", return_value=json.dumps({"plugins": [
                         {"name": "engineering-governance", "source": {"ref": identities[1]["sha"]}}]})):
                    self.assertEqual(updater.status(root, [("host", new)]), 0)
                    updater.activate(root, updater.installed(root, identities[0])[0])
                    self.assertEqual((root / "current").resolve(), old)
                    self.assertEqual(updater.status(root, []), 1)
                (new / "rules/AGENTS.md").write_text("drift")
                with self.assertRaises(ValueError):
                    updater.install(root, identities[1])
                self.assertEqual((root / "current").resolve(), old)
                bad = dict(identities[0], digest="0" * 64)
                with self.assertRaises(ValueError):
                    updater.installed(root, bad)
                self.assertEqual((root / "current").resolve(), old)

    def test_archive_rejects_traversal_and_symlink(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("eg_update", ROOT / "scripts/plugin-update.py")
        updater = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(updater)
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "bad.zip"
            for name, symlink in (("../outside", False), ("skills/architecture/link", True)):
                with self.subTest(name=name):
                    with zipfile.ZipFile(archive, "w") as z:
                        info = zipfile.ZipInfo(name)
                        if symlink:
                            info.create_system = 3
                            info.external_attr = 0o120777 << 16
                        z.writestr(info, "bad")
                    identity = {"digest": hashlib.sha256(archive.read_bytes()).hexdigest()}
                    with self.assertRaises(ValueError):
                        updater.archive_files(archive, identity)


if __name__ == "__main__":
    unittest.main()
