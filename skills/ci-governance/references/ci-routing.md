# Portable CI routing

The `ci-governance` Skill guides test selection and onboarding. The bundled [ci-router.py](../scripts/ci-router.py) accepts any Git repository to discover manifests, scaffold a starter catalog, validate path hygiene, plan affected lanes, or execute local accepted-base tests.

## First adoption without a bootstrap deadlock

1. **Discover & scaffold:** inspect existing workflows and test commands, then run:
   - `python3 <SKILL_DIR>/scripts/ci-router.py discover --repo-root PROJECT`
   - `python3 <SKILL_DIR>/scripts/ci-router.py scaffold --repo-root PROJECT > .github/ci-capabilities.json` (review and customize every generated command and Runner label before committing). In a monorepo with both a root manifest and subpackages, tighten any starter root `"**"` lane to explicit root files/shared packages (`package.json`, `packages/shared/**`, `scripts/**`) so future unmapped services trigger `UNMAPPED_TRACKED_PATHS` instead of being masked by `"**"`.
2. **Phase A (Catalog on default branch):** commit reviewed `.github/ci-capabilities.json` (see [example](../assets/examples/ci-capabilities.example.json)) and validate it with `ci-router.py check-catalog --repo-root PROJECT --require-complete-mapping` so zero dead globs, unmapped/`release`-only-blind source files, or doc-masquerading symlinks exist. To dry-run an unmerged catalog edit locally via `plan`, pass `--config-source file` (or `--config-source head`).
3. **Phase B (Caller workflow):** adopt [ci-caller.example.yml](../assets/examples/ci-caller.example.yml), which pins the released workflow tag (`@v0.11.2`) and enables PR `concurrency` cancellation so redundant pushes never queue stale self-hosted runs. Retire overlapping heavy CI triggers in the same change.
4. **Trust rule:** PRs may edit `.github/ci-capabilities.json` and have the new JSON validated as data, but CI executes **only commands from the accepted baseline**. Note that edits to `tests/**` or `.github/**` inside a PR still run on the PR code tree, so enforce human / `CODEOWNERS` review on test and workflow edits.

## Local agent and developer invocation

    python3 <SKILL_DIR>/scripts/ci-router.py discover --repo-root PROJECT
    python3 <SKILL_DIR>/scripts/ci-router.py scaffold --repo-root PROJECT
    python3 <SKILL_DIR>/scripts/ci-router.py check-catalog --repo-root PROJECT --require-complete-mapping
    python3 <SKILL_DIR>/scripts/ci-router.py plan --repo-root PROJECT --worktree --config-source file --stage milestone
    python3 <SKILL_DIR>/scripts/ci-router.py run --repo-root PROJECT --trusted-ref auto --stage milestone --keep-going --jobs 2

- **Zero-plumbing local defaults & post-commit accuracy:** `--repo-root` defaults to `.`; `--base` / `--head` accept symbolic Git refs (such as `origin/main` or `HEAD`). When omitted in local `plan` / `run`, `--head` defaults to `HEAD` and `--base` automatically resolves `merge-base(origin/HEAD, HEAD)`—covering both **committed feature-branch edits and dirty worktree/untracked changes** without zero-diff blind spots after `git commit`.
- `--worktree` diffs working-tree changes directly against `merge-base(base, head)` plus untracked files, eliminating false positives when edits are reverted before running.
- Local `run` executes lanes in topological order (`requires` prerequisites and lighter tiers `V1 -> V2 -> V3` first), prints `[eg-ci k/n]` lane progress and `duration_ms` to `stderr`, supports `--jobs N` (`1`–`16`) for parallel execution within each dependency wave, and supports `--keep-going` to continue independent lanes while marking dependent lanes `DEPENDENCY_FAILED`.
- For local `run`, `--trusted-ref auto` (or `refs/remotes/origin/<default-branch>`) is verified against `origin/HEAD` (or `--default-branch` when `origin/HEAD` is unset); task branches are never trusted command sources. Consumer repos can wrap this one-liner behind a `Makefile` or `package.json` `"test:affected"` target.

## Stage tiering, `supersedes`, and catalog schema

Each entry in `tests` supports:

- `id`, `tier` (`V1` | `V2` | `V3`), `paths`, `runner`, `command`, optional `setup`, `cwd`, `timeout_minutes`, `fork_safe`, `requires`.
- **`stages` (optional):** subset of `["milestone", "ready", "release"]`. When omitted, `V1`/`V2` lanes default to `["milestone", "ready", "release"]`, while heavy `V3` lanes default to `["ready", "release"]` so `milestone` stays fast. Files covered only by `release`-only lanes still flag `PARTIAL_UNMAPPED` on `ready` if no `ready` lane covers them.
- **`supersedes` (optional):** lower-or-equal tier test IDs fully covered by this broader lane (for example, a full `unittest` suite superseding single-file suites). When the superset lane runs in `milestone`/`ready`/`release`, redundant subset lanes not required by other remaining lanes are dropped and recorded in `superseded_test_ids`.
- **`exclude_paths` / `include_docs`:** `documentation_paths` exemptions (`archive/**`, `docs/**`, etc.) are evaluated **before** module wildcards (`apps/web/**`) for regular descriptive text files unless a lane explicitly sets `"include_docs": true`. Paths excluded by `exclude_paths` and covered by no other lane fail closed as `unmapped_paths`.

## Optional Python `import_only_alternatives` & specialist evidence

- A trusted `V2`/`V3` lane may declare `"import_only_alternatives": ["import-contracts"]` backed by real import/contract tests. When an in-place Python edit changes only top-level import targets while preserving bindings and remaining AST, `ready`/`milestone` plans substitute the lighter lane.
- **Security invariant:** `import_only_alternatives` only applies when `source_trust == "internal"`. External **fork PRs** never substitute away `fork_safe: false` lanes (`fork_blocked_tests` and `review_required: true` remain enforced).
- For separate Browser or cross-repo workflows, `ci-router.py import-only --repo-root PROJECT --base BASE_SHA --head HEAD_SHA` outputs read-only `changed_paths` and `import_only_paths` without loading or running commands.

## Reusable GitHub Actions trust boundaries

- The reusable workflow in `v0.11.2` (`.github/workflows/ci-router-reusable.yml`) uses `${{ job.workflow_ref }}`, `${{ job.workflow_sha }}`, `${{ job.workflow_repository }}`, and `${{ job.workflow_file_path }}` to identify the called workflow. The migration allowlist contains exactly `Lost0rz/Engineering-Governance` and `Lost0rz-Lab/Engineering-Governance` (case-insensitive repository identity), and requires the ref repository to equal the called workflow repository. Checkout uses only the allowlisted canonical name. It fails closed unless the repository and path match this workflow and the ref is an immutable `vX.Y.Z` release tag or matching 40-char commit SHA; mutable branches, pull refs, prerelease tags, and mismatched SHAs are rejected. Checkout uses the exact `${{ job.workflow_sha }}` commit, then `git -C governance rev-parse HEAD` verifies that commit before `ci-router.py` runs.
- On `pull_request`, the router verifies `HEAD^2 == github.event.pull_request.head.sha`, binds `BASE_SHA` and `CONFIG_REF` to the tested merge commit's parent 1 (`HEAD^1`), and runs selected tests on the merged revision (`${{ github.sha }}`) with `persist-credentials: false`.
- Optional `control_runner` JSON labels move `route` and `result` control jobs onto a self-hosted runner for internal PRs while forcing `ubuntu-latest` for fork PRs. Fork PRs may execute only `fork_safe: true` lanes on GitHub-hosted runner labels and fail closed if any non-fork-safe lane is needed.
- Protect required check entrypoints (such as `EG Ready verification`) via GitHub branch protection rules, because a PR can propose edits to its own caller workflow.

## EG-CI01 dual-mode classification preview (not active CI routing)

- `EG_CI_CAPABILITIES_V1` continues to select and execute exactly as before. Do not switch accepted catalogs or workflow callers to V2 yet.
- `EG_CI_CAPABILITIES_V2` is a draft inspection contract: `mode: domain` uses explicit domain `id`, `paths`, `public_contracts` and test declarations; `mode: lightweight` uses a supported `adapter` and optional `adapter_options` (`root`, `project`, `scheme`, `test_target`). Both accept `documentation_paths`, `classification` overrides and optional test declarations in lightweight mode. Domain mode requires tests; lane fields retain existing command/runner validation and add `scope`, `domains`, and V0 tier. `scope: full` is a declaration: nonempty `paths`, `exclude_paths` and `include_docs: true` are rejected. Non-full lanes cannot require or supersede a full lane.
- Supported adapter names are Python pytest/unittest, Node, Swift Package/Xcode and Shell; adapter command generation is **not implemented** in CI01. Candidate domain membership is not a coverage proof. Multiple matches are reported, not silently resolved.
- Explicit classification kinds: `DOCUMENTATION` (exact descriptive text path only), `GOVERNANCE_CONTRACT`, `PUBLIC_CONTRACT`, `SHARED_RUNTIME`, `SECURITY`, `TEST_ONLY`, `TEST_INFRASTRUCTURE`, `TEST_CONFIG`, `BUILD_CONFIG`, `DEPENDENCY`. Primary kind is not a coverage decision: `impact_flags`, `declared_kinds` and `classification_conflict` preserve additional impacts even when a recognized control/configuration kind has precedence. Owner candidates and declared contract domains are separate evidence; ambiguity is not silently resolved. Nonregular and executable descriptive files report UNKNOWN. Semantic document filename hints (including workflow, architecture, authority and baseline) require explicit classification; these are conservative hints, not proof of document semantics. Ordinary documentation is only a candidate, never a new test exemption in V1. Test infrastructure/configuration and dependency/build variants have dedicated recognition. Git executable evidence is collected from both comparison trees and, in local worktree preview, the index and actual filesystem mode.
- Read-only inspection: `python3 <SKILL_DIR>/scripts/ci-router.py preview --repo-root PROJECT --base origin/main --head HEAD --config-source file --worktree`. Explicit comparison base is required; use `--config-source base` or `head` for commit-bound inspection. Output is `EG_CI_CLASSIFICATION_V1`, `PREVIEW_ONLY`, `NOT_RUN`, `execution_allowed: false`, `review_required: true`; there is no matrix or executable plan. Output goes to stdout only. GitHub output, artifact writes and execution flags are rejected.
- `plan`, `run`, `check-catalog` reject V2 with `V2_PREVIEW_ONLY_USE_PREVIEW`. CI02/CI03 must implement and verify the actual planners before V2 can be used for readiness. No automatic fallback/full execution is introduced in CI01.
