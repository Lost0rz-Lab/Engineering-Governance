#!/usr/bin/env python3
"""Update, inspect or roll back one shared Engineering Governance release.
Host installations are read-only observations; no host configuration is rewritten.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import tempfile
import zipfile

REPO = "Lost0rz-Lab/Engineering-Governance"
DOMAINS = {"architecture", "ci-governance", "codebase-context", "engineering-workflow",
           "evidence-audit", "incident-doctor", "ui-design"}
MANIFESTS = ("plugin.json", ".codex-plugin/plugin.json", ".claude-plugin/plugin.json")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def gh(*args):
    return subprocess.check_output(["gh", *args], text=True)


def release(tag=None):
    if tag is not None:
        require(re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag), "Invalid release tag")
    suffix = "latest" if tag is None else "tags/" + tag
    obj = json.loads(gh("api", f"repos/{REPO}/releases/{suffix}"))
    tag = obj["tag_name"]
    require(re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag), "Invalid release tag")
    require(not obj["draft"] and not obj["prerelease"], "Not a stable release")
    ref = json.loads(gh("api", f"repos/{REPO}/git/ref/tags/{tag}"))["object"]
    sha = ref["sha"]
    require(ref["type"] == "commit" and re.fullmatch(r"[0-9a-f]{40}", sha),
            "Expected immutable commit tag")
    name = f"engineering-governance-web-preview-{tag[1:]}-{sha[:12]}.zip"
    assets = [a for a in obj["assets"] if a["name"] == name and a["state"] == "uploaded"]
    require(len(assets) == 1, "Missing unique release archive")
    digest = assets[0].get("digest") or ""
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", digest), "Missing GitHub asset digest")
    return {"tag": tag, "sha": sha, "name": name, "digest": digest[7:]}


def archive_files(archive, identity):
    require(hashlib.sha256(archive.read_bytes()).hexdigest() == identity["digest"],
            "Release archive digest mismatch")
    files = {}
    with zipfile.ZipFile(archive) as z:
        for item in z.infolist():
            name = item.filename
            path = PurePosixPath(name)
            mode = item.external_attr >> 16
            require(not item.is_dir() and not path.is_absolute() and
                    str(path) == name and ".." not in path.parts and
                    "\\" not in name and name not in files and
                    stat.S_IFMT(mode) in (0, stat.S_IFREG),
                    f"Unsafe or duplicate archive entry: {name}")
            require(name in (*MANIFESTS, "PREVIEW_SOURCE_SHA.txt", "rules/AGENTS.md")
                    or (len(path.parts) >= 3 and path.parts[0] == "skills"
                        and path.parts[1] in DOMAINS), f"Unexpected runtime entry: {name}")
            files[name] = (z.read(item), 0o755 if mode & 0o111 else 0o644)
    for name in MANIFESTS:
        obj = json.loads(files[name][0])
        require(obj["name"] == "engineering-governance" and
                obj["version"] == identity["tag"][1:], f"Manifest mismatch: {name}")
    require(files["PREVIEW_SOURCE_SHA.txt"][0].decode().strip() == identity["sha"],
            "Source SHA mismatch")
    require("rules/AGENTS.md" in files, "Missing global rules")
    require({name.split("/")[1] for name in files if name.endswith("/SKILL.md")
             and len(name.split("/")) == 3} == DOMAINS, "Missing domain skill")
    return files


def check_bundle(bundle, files):
    require(bundle.is_dir(), f"Missing bundle: {bundle}")
    observed = set()
    for path in bundle.rglob("*"):
        require(not path.is_symlink(), f"Unexpected symlink: {path}")
        if path.is_dir():
            continue
        name = path.relative_to(bundle).as_posix()
        require(path.is_file() and name in files and
                path.read_bytes() == files[name][0] and
                stat.S_IMODE(path.stat().st_mode) == files[name][1],
                f"Bundle drift: {path}")
        observed.add(name)
    require(observed == set(files), "Missing bundle files")


def installed(root, identity):
    root = root.expanduser().resolve()
    require(not (root / "releases").is_symlink(), "Release parent must not be a symlink")
    folder = root / "releases" / identity["tag"]
    require(not folder.is_symlink(), "Release directory must not be a symlink")
    archive = folder / identity["name"]
    bundle = folder / "engineering-governance"
    require(not archive.is_symlink() and not bundle.is_symlink(), "Unexpected release symlink")
    files = archive_files(archive, identity)
    check_bundle(bundle, files)
    return bundle, files


def activate(root, bundle):
    root = root.expanduser().resolve()
    current = root / "current"
    require(not current.exists() or current.is_symlink(), "Refusing to replace non-link current")
    with tempfile.TemporaryDirectory(dir=root) as temp:
        link = Path(temp) / "current"
        link.symlink_to(bundle)
        os.replace(link, current)


def install(root, identity):
    root = root.expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    releases = root / "releases"
    require(not releases.is_symlink(), "Release parent must not be a symlink")
    releases.mkdir(exist_ok=True)
    dest = releases / identity["tag"]
    if not dest.exists():
        require(not dest.is_symlink(), "Release directory is a dangling symlink")
        with tempfile.TemporaryDirectory(dir=releases) as temp:
            stage = Path(temp) / "stage"
            stage.mkdir()
            gh("release", "download", identity["tag"], "--repo", REPO,
               "--pattern", identity["name"], "--dir", str(stage))
            files = archive_files(stage / identity["name"], identity)
            bundle = stage / "engineering-governance"
            bundle.mkdir()
            for name, (data, mode) in files.items():
                path = bundle / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
                path.chmod(mode)
            check_bundle(bundle, files)
            stage.rename(dest)
    bundle, _ = installed(root, identity)
    activate(root, bundle)
    return bundle


def status(root, hosts):
    root = root.expanduser().resolve()
    latest = release()
    current = root / "current"
    require(current.is_symlink(), "No managed current link")
    target = current.resolve(strict=True)
    require(target.parent.parent == root / "releases" and
            target.name == "engineering-governance", "Unexpected current target")
    identity = release(target.parent.name)
    bundle, files = installed(root, identity)
    require(target == bundle, "Current target mismatch")
    marketplace = json.loads(gh("api", f"repos/{REPO}/contents/.agents/plugins/marketplace.json",
                                 "-H", "Accept: application/vnd.github.raw+json"))
    pins = [p["source"]["ref"] for p in marketplace["plugins"]
            if p["name"] == "engineering-governance"]
    checks = {"shared_bundle": "PASS" if identity == latest else "VERSION_DRIFT",
              "marketplace": "PASS" if pins == [latest["sha"]] else "VERSION_DRIFT"}
    for name, path in hosts:
        try:
            check_bundle(path.resolve(strict=True), files)
            checks[name] = "FILES_MATCH" if identity == latest else "VERSION_DRIFT"
        except (OSError, ValueError):
            checks[name] = "DRIFT_OR_MISSING"
    print(json.dumps({"current": identity, "latest": latest, "checks": checks,
                      "host_runtime": "RELOAD_AND_VERIFY_REQUIRED",
                      "chatgpt_web": "SEPARATE_UPDATE_AND_READBACK_REQUIRED",
                      "unlisted_hosts": "NOT_VERIFIED"}, indent=2))
    return 0 if all(v in ("PASS", "FILES_MATCH") for v in checks.values()) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("update", "status", "rollback"))
    parser.add_argument("--root", type=Path, default=Path.home()/".local/share/engineering-governance")
    parser.add_argument("--tag", help="Explicit stable release tag for update or rollback")
    parser.add_argument("--host", action="append", default=[], metavar="NAME=BUNDLE_PATH",
                        help="Read-only file comparison for an explicitly registered host")
    args = parser.parse_args()
    try:
        root = args.root.expanduser().resolve()
        hosts = []
        for value in args.host:
            name, sep, path = value.partition("=")
            require(sep and name and path and name not in {"shared_bundle", "marketplace"}
                    and name not in {n for n, _ in hosts}, "Invalid or duplicate host")
            hosts.append((name, Path(path).expanduser()))
        if args.action == "status":
            require(args.tag is None, "--tag is not supported for status")
            return status(root, hosts)
        require(not hosts, "--host is read-only and supported only by status")
        if args.action == "rollback":
            require(args.tag, "Rollback requires --tag")
            identity = release(args.tag)
            bundle, _ = installed(root, identity)
            activate(root, bundle)
        else:
            identity = release(args.tag)
            bundle = install(root, identity)
        print(json.dumps({"shared_bundle": str(bundle), "identity": identity,
                          "host_runtime": "RELOAD_AND_VERIFY_REQUIRED",
                          "chatgpt_web": "SEPARATE_UPDATE_AND_READBACK_REQUIRED"}, indent=2))
        return 0
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError, zipfile.BadZipFile) as exc:
        parser.exit(1, f"UPDATE CHECK FAILED: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
