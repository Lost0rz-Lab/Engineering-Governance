# Native V2 CI routing

This is the current operational reference. Historical design decisions, migration probes, run receipts and RA-01–RA-11 cleanup evidence remain in the [previous immutable revision](https://github.com/Lost0rz-Lab/Engineering-Governance/blob/2b683c75397e02d6b642eaf06cbf848cd89dbaf0/skills/ci-governance/references/ci-routing.md). The native V2 source targets `v0.13.1` (audit policy clarification; CI engine unchanged). A manifest version or source commit is not a published plugin release: verify the matching GitHub Release, exact source SHA and artifact digest before plugin installation. Consumer CI migration is separately bound to reviewed immutable workflow commits. At candidate preparation the last published release was `v0.12.0`. Do not install legacy workflows from this tree.

## Adoption and trust boundary

Use one accepted catalog and one ordinary CI execution owner per repository. Keep product tests, report adapters, release jobs and actual runtime obligations project-owned. Do not copy Merloom's number of lanes or its private runner profile into every consumer.

1. Inventory actual tracked paths, workflows, resolved test targets, prerequisites, test reports, push/manual/release obligations and runner constraints. `python3 <SKILL_DIR>/scripts/ci-router.py discover --repo-root PROJECT` supplies manifest hints; it is not execution evidence.
2. Choose [Lightweight](../assets/examples/ci-capabilities.example.json) for a simple single application/tool or Domain (see the starter below) when genuine independent ownership and contract consumers justify it. Both are starter declarations, not drop-in executable projects: supply the named project-owned scripts, paths and native report adapters. Use only the lanes and minimum depth justified by actual obligations. Path overlap alone does not justify merging or deleting tests.
3. Accept the reviewed `.github/ci-capabilities-v2.json` on the default branch first. Run `check-v2-catalog --repo-root PROJECT --config-ref COMMIT` against the exact committed inventory. Compare old/new affected selections at Ready/milestone and explicit scopes where applicable, including additions/deletions, shared contracts and test infrastructure. Verify real native reports for affected commands, not just plan parity. Synthetic path inventory is not actual runtime coverage.
4. Choose the execution profile. The [SHA-pinned Hosted caller](../assets/examples/ci-caller.example.yml) supports internal default-branch Ready PRs with one fixed runner platform (Linux by default or reviewed `with: hosted_runner: macos-26`); external forks are plan-only. This starter is intentionally Ready-only; the newer Hosted reusable workflow supports accepted-main push and explicit manual scopes as described below. Preserve existing push/manual/release obligations when selecting a production caller. For private macOS consumers, use the separately reviewed private profile below; repository identity, runner-group admission and supported events must be established before cutover. Do not silently substitute a different platform or broaden runner permissions.
5. Switch the ordinary CI caller and retire the superseded executor/catalog/Shadow in one reviewed cutover after the V2 catalog is accepted. Keep independent provider, cross-repository, platform acceptance and publish/release jobs where they protect distinct obligations. Preserve existing required checks where available; when not available, apply the established reviewed CI-before-merge process. Verify actual Ready execution and the preserved main/manual paths. Remove migration-only jobs after their evidence is recorded. Never use green plan-only/collection-only results as proof of executed tests.

Catalog changes require review of exact candidate bytes; commands come from the accepted baseline. The current Agent may review the evidence; a separate model is not required by the plugin. Preserve the repository administrator's review declaration and all existing execution trust boundaries. An immutable workflow source pin is not a packaged plugin release. Onboarding does not create a second CI router, permanent Shadow, new recurring approval, or additional routine audit jobs.

For reusable GitHub-hosted execution, an internal Ready PR may use an ephemeral candidate catalog only when the pinned host enables `--allow-hosted-candidate-catalog`: the PR head catalog must pass `check-v2-catalog` inventory probes for both Ready and milestone, and every selected lane must target exactly `ubuntu-latest` or `macos-26`. Its plan and receipt identify `HOSTED_INTERNAL_CANDIDATE_CATALOG`, bind the accepted-base and candidate digests, and carry no merge authority. Fork PRs remain `FORK_PLAN_ONLY`; private self-hosted Mac execution remains `ACCEPTED_BASE_ONLY` and retains its review requirement. A supplied applicable `EG_V2_CATALOG_REVIEW` digest is still checked.

Default minimum depth for `BUILD_CONFIG` is V1. Explicit `release`/`full` routing selects eligible `scope: full` lanes and their prerequisites when any exist; otherwise it selects eligible non-focused lanes. Focused lanes remain isolated from full and release runs. `check-v2-catalog` blocks gaps in either Ready or milestone inventory.

### Domain catalog starter

Copy the JSON below to the project's `.github/ci-capabilities-v2.json` and replace example paths and commands with the real project contract. It is a routing fixture, not a drop-in runnable project. The existing Lightweight JSON starter remains the default for single applications and template projects.

<!-- DOMAIN_CATALOG_START -->
```json
{
  "contract": "EG_CI_CAPABILITIES_V2",
  "mode": "domain",
  "documentation_paths": [
    "docs/**",
    "README.md"
  ],
  "classification": {
    "GOVERNANCE_CONTRACT": [
      "scripts/**"
    ],
    "PUBLIC_CONTRACT": [
      "src/catalog/contracts.py"
    ]
  },
  "domains": [
    {
      "id": "repository",
      "paths": [
        ".github/**",
        "scripts/**",
        "tests/test_ci_*.py"
      ],
      "public_contracts": [
        "scripts/ci-unittest-junit.py"
      ],
      "contract_consumers": {
        "catalog": [
          "scripts/ci-unittest-junit.py"
        ],
        "orders": [
          "scripts/ci-unittest-junit.py"
        ]
      }
    },
    {
      "id": "catalog",
      "paths": [
        "src/catalog/**",
        "tests/test_catalog_*.py"
      ],
      "public_contracts": [
        "src/catalog/contracts.py"
      ],
      "contract_consumers": {
        "orders": [
          "src/catalog/contracts.py"
        ]
      }
    },
    {
      "id": "orders",
      "paths": [
        "src/orders/**",
        "tests/test_orders_*.py"
      ]
    }
  ],
  "tests": [
    {
      "id": "repo-contracts",
      "tier": "V2",
      "scope": "domain",
      "domains": [
        "repository"
      ],
      "paths": [
        ".github/**",
        "scripts/**",
        "tests/test_ci_*.py"
      ],
      "runner": [
        "ubuntu-latest"
      ],
      "command": [
        "python3",
        "-B",
        "scripts/ci-unittest-junit.py",
        "--pattern",
        "test_ci_*.py"
      ],
      "timeout_minutes": 10
    },
    {
      "id": "catalog-unit",
      "tier": "V2",
      "scope": "domain",
      "domains": [
        "catalog"
      ],
      "paths": [
        "src/catalog/**",
        "tests/test_catalog_*.py",
        "scripts/ci-unittest-junit.py"
      ],
      "runner": [
        "ubuntu-latest"
      ],
      "command": [
        "python3",
        "-B",
        "scripts/ci-unittest-junit.py",
        "--pattern",
        "test_catalog_*.py"
      ],
      "timeout_minutes": 15
    },
    {
      "id": "orders-unit",
      "tier": "V2",
      "scope": "domain",
      "domains": [
        "orders"
      ],
      "paths": [
        "src/orders/**",
        "tests/test_orders_*.py",
        "src/catalog/contracts.py",
        "scripts/ci-unittest-junit.py"
      ],
      "runner": [
        "ubuntu-latest"
      ],
      "command": [
        "python3",
        "-B",
        "scripts/ci-unittest-junit.py",
        "--pattern",
        "test_orders_*.py"
      ],
      "timeout_minutes": 15
    }
  ]
}
```
<!-- DOMAIN_CATALOG_END -->

### Redundancy retirement checklist

- Retire old ordinary CI catalog, duplicate push matrix/result and legacy installation fallback only when the accepted V2 caller owns the same obligations.
- Treat crosswalk, Shadow, pilot and comparison jobs as migration evidence, not permanent ordinary CI. Keep a truly independent environment probe only if an active diagnostic obligation remains.
- Compare normalized command/cwd/setup/runner, exact test targets, stage and prerequisites before eliminating duplicate tests. Preserve distinct assertion contexts and real cross-repo/provider checks.
- Keep `V0`–`V3` verification depths and versioned evidence contract names; these are not V1 executors. Historical immutable pins, archive records and deletion-path coverage are not active duplicate code.
- Record old/new pin, actual selected lanes and native receipts, removed entrypoints, retained exceptions and main smoke result in the consumer PR. Do not remove shared compatibility assets while any active consumer still references them.

## Catalog and selection

`EG_CI_CAPABILITIES_V2` supports Domain mode with explicit ownership and public contracts, and Lightweight mode with adapter and optional adapter options. Both use shared path and change-status predicates, V0–V3 depth, explicit lane scope, stages, dependencies, commands, runner labels, cwd and timeout. V0 is non-test static verification; V1/V2/V3 here denote verification depth, not an old engine. An explicitly reviewed V1–V3 lane may declare `evidence_kind: "command"` for a non-test command (lint, build, artifact validation or collection-only checks). This preserves its depth, paths, prerequisites and exit gate without generating or claiming JUnit. V0 remains implicit command-only; all other lanes retain strict native JUnit by default. Command-only lanes cannot supply test/line coverage, use skip policy, or join Xcode test batches. Mixed test/build recipes must retain their actual test reports; this field is not a way to waive them. Documentation rules only cover regular descriptive paths; executable or nonregular files require review. Full scope is explicit, not an automatic fallback. Supersedes is review evidence only; accepted plans never automatically prune.

Classification: `preview --repo-root PROJECT --base BASE --head HEAD --config-source base`. For local inspection only, `--config-source file --worktree` can include uncommitted changes. Explicit base is required. The report is read-only stdout JSON, not execution authority. Use `import-only --repo-root PROJECT --base BASE --head HEAD` to inspect Git-derived Python import-change evidence. A reviewed Domain catalog may explicitly declare `import_only_alternatives` on a V3 command fanout with prerequisites. Alternatives must be same-runner V2 lanes including a collection/command check and real tests. Only internal committed affected Ready/milestone changes proven by the existing Python import-only AST check can select this route. Mixed matching changes, independently required fanout, unproven edits or unmet path/Domain/status coverage retain the original route. No supersedes pruning, no lower minimum depth, no new approval gate. Record selected alternatives in the digest-bound plan.

## Proportional route maintenance

- Start from actual workflow jobs, resolved commands and test targets on the accepted catalog. Separate path overlap, duplicated invocation, repeated test targets, environment setup and independent required checks; overlapping paths alone do not prove repeated tests.
- Prefer one canonical lane for genuinely identical execution obligations, with the union of relevant path/status/Domain triggers and preserved stage, depth and dependency coverage. For partially overlapping suites, assign shared targets one owner, preserve each original affected route and verify relevant execution contexts; retain intentional independent checks. Inspect dynamic target lists from actual logs, not shell text alone.
- Shared infrastructure must identify its actual consumers. Use explicit path-specific contract edges and integration triggers; do not replace a broad prerequisite fanout with another broad wildcard. Repeated setup is a separate runner-isolation concern, not grounds to drop a test.
- Use existing coverage and redundancy inspection on demand during catalog maintenance, not as extra routine Ready jobs. Do not automatically prune selected lanes or impose new gates. During adoption, review the accepted candidate catalog and verify preserved obligations before changing the production pin.
- Local developer tests, formal accepted execution and read-only audit are distinct. Reuse exact-identity execution receipts for verdicts; do not rerun successful checks merely to obtain a second review. Refresh evidence when the tested identity, obligation or execution context changes.

## EG-CI02 Domain plan preview (read-only)

- `domain-plan --repo-root PROJECT --base BASE --head HEAD --config-source file --stage ready` reads the V2 Domain catalog and produces `EG_CI_DOMAIN_PLAN_PREVIEW_V1`. The existing `preview` command remains classification-only; The preview cannot execute commands.
- A Domain may declare `contract_consumers`, a map from another declared Domain ID to a nonempty list of that owner's explicitly declared `public_contracts` patterns (e.g. `{"publication": ["api/rfq.json"]}`). Each edge is path-specific: only a changed contract matching that edge expands one hop to that consumer. No recursive consumer traversal or expansion of unrelated contracts. A lane must match the actual path (including excludes); ordinary lanes require their declared Domains to be within the affected set, while integration lanes follow their explicit trigger policy. Multi-Domain integration lanes may declare `integration_trigger`: `all_affected` (default, every participant evidenced jointly by lane-matched paths), `any_affected` (at least one participant evidenced by a matching path), or `contract_impact` (a matched path carries a declared owner-to-consumer contract edge within the lane). Unrelated paths outside the lane cannot expand it. Integration is explicit, not a broad wildcard inference. Unknown/conflicting ownership is diagnosed rather than falling back to full.
- `--preview-scope affected` (default) selects path-matched stage-eligible lanes, `domain --preview-domain ID` previews that Domain alone, `focused --preview-lane ID` previews a named non-full lane, `full` explicitly previews all stage-eligible lanes. Draft/none defer selection; release alone does not imply full. `--stage focused` is not used for the new preview. V0–V3 describe depth, not repository scope.
- Preview-only minimum depth is V2 for public/shared/security/dependency/test-infrastructure/test-config impact, V0 for recognized doc/governance/CI/build config, otherwise V1. Optional `minimum_levels` rules contain `paths` and a nonempty `minimum_level` map keyed by milestone/ready/release (V0–V3). The effective minimum is the maximum of baseline and all applicable matching stage rules, never lower. Ordinary descriptive documents ignore broad minimum-level patterns; only an exact-path rule can deliberately raise their minimum and disable their V0-only candidate exemption. These floors diagnose declared depth, not proof of executed assertions or impact-specific coverage. Every impacted Domain must have path-matched coverage at minimum depth; global lanes or unrelated prerequisites do not prove owned Domain coverage. Pure descriptive docs are candidates, not readiness exemptions; affected scope selects only opted-in V0 lanes for those paths, without requiring Domain business coverage. Explicit higher-tier matches for non-documentation impacts are not truncated. Exclusions, stage, fork safety and prerequisite failure are reported; non-full requests cannot pull in full lanes. Supersedes pruning is intentionally deferred pending coverage evidence.
- Output includes path impacts, selected lanes with reasons and prerequisites, excluded lanes, mapping issues and effective level. All output is non-executable, `PREVIEW_ONLY`, `NOT_RUN`, `review_required: true`; no matrix, commands, files or GitHub output. Domain/Focused previews are not affected-scope coverage claims. `--source-trust fork` previews withheld unsafe lanes.

- `PUBLIC_CONTRACT`, `SHARED_RUNTIME` and `SECURITY` are additive impact attributes, not mutually exclusive primary types. Competing structural classifications and documentation overrides of control/impact files remain conflicts. Domain ownership ambiguity still requires diagnosis. Reports have JSON-compatible types (including boolean `unresolved`); no preview output is execution authority.

## EG-CI03A shared filtering and Lightweight foundation (read-only)

- Both V2 modes share the positive path / final exclusion / optional change-status predicate. `path_groups` is an optional flat map of group IDs to validated inclusion patterns. A lane can declare `path_groups` references together with or instead of `paths`; groups are expanded without changing the catalog. No nested references or implicit Domain dependencies. Full lanes cannot reference groups. `change_statuses` optionally restricts path matching to `added`, `modified`, `deleted`, `type_changed`, `copied_from`, `unknown`; explicit manual scopes still select by lane/stage. Rename endpoints retain delete/add status and peer evidence. Worktree untracked files are added (including re-created rename sources), and disagreement between status and path snapshots is blocked; preview uses the existing merge-base comparison, not event-specific comparison yet.
- `lightweight-plan --repo-root PROJECT --base BASE --head HEAD --config-source file --stage ready` uses the same planner as Domain mode but without Domain ownership or consumers. Explicit optional lanes use the existing scope/level/stage/fork/prerequisite rules. No domain scope in Lightweight mode. `matched_files` and `matched_count` explain actual path hits, not execution results. Unknown/missing mappings remain diagnostics; no fallback to full.
- The adapter name and optional `adapter_options.root` limit test filename-convention discovery against regular paths in the tested HEAD. Python pytest/unittest, Node, Swift Package/Xcode and Shell conventions return candidate test files only; test-name conventions exclude generic helper files, collisions among test names or source names are ambiguous, deleted tests require review, and uncommitted tests are not treated as available committed tests. Project/scheme/test_target are retained declarations, not inspected or executed in this batch. Candidates cannot satisfy lane coverage, authorize commands, or become a Ready claim. Framework-specific target verification, trusted command generation and actual execution are later gates.
- Output `EG_CI_LIGHTWEIGHT_PLAN_PREVIEW_V1` is always `PREVIEW_ONLY`, `NOT_RUN`, `review_required: true`, `execution_allowed: false`. No commands, matrix, files or GitHub outputs; No additional Node.js dependency or third-party Action.

## Shared filter fusion: per-rule change-status evidence

Reference design reviewed: [paths-filter filter.ts](https://github.com/dorny/paths-filter/blob/f3360c560367c9daf72b88c0e6164162034c5721/src/filter.ts) and [git.ts](https://github.com/dorny/paths-filter/blob/f3360c560367c9daf72b88c0e6164162034c5721/src/git.ts), independently implemented in the existing Python router. No imported TypeScript, picomatch, third-party Action or new runtime. The same compiled predicate is used by both V2 modes.

- Optional lane `include_rules` and `exclude_rules` each contain up to 24 objects with `paths`, `path_groups` and optional nonempty `statuses`. At least one positive inclusion is required for non-full lanes. Named groups remain flat. Leading `!` is rejected consistently in V2 patterns, including shorthand and named groups: use the explicit inclusion/exclusion fields. V2 retains the existing `*`, `**`, `?` pattern syntax rather than importing picomatch syntax. Existing shorthand paths/groups and exclusions remain supported; `change_statuses` is a lane-wide intersection constraint. Full lanes must not declare automatic filtering. Expanded patterns are bounded.
- Each distinct change status is evaluated independently. A positive match is necessary, and an exclusion for that same status is final regardless of ordering. Unconditional excludes veto every status. A re-created rename source can have both added and deleted evidence; excluding added must not erase deleted. Explicit manual scopes retain stage/authority semantics, not path filters.
- Selected lanes emit `filter_evidence` for each matched path with per-status matching rule identifiers, concrete patterns and exclusion outcomes. Missing coverage of some statuses at the declared minimum depth produces `CHANGE_STATUS_COVERAGE_MISSING`; zero matching sufficient lanes still produces `PATH_LEVEL_COVERAGE_MISSING`. These are declared path/status coverage diagnostics, not proof of actual test assertions. Ordinary doc V0 restrictions, Domain impact expansion, prerequisite gates and fork safety remain above the filter. Static target recipes are not executable authority.

- Fusion audit hardening: path predicates are computed once per rule/path and reused across statuses. Excluded lanes report up to 32 rejected candidate paths with per-status evidence, total count and truncation flag; `FILTER_REJECTED` is used only where no path passed the filter for a stage-eligible lane. Stage-ineligible lanes report `LANE_STAGE_INELIGIBLE` without computing unused path rejection evidence. Accepted planning retains the specific path/domain/status root cause rather than adding redundant generic blockers; missing diagnostics still fail closed. Explicit unknown Git events are unresolved rather than being accepted by a matching status declaration. Node .mts/.cts, Node test- filenames, unittest test-prefix names and Shell test naming use consistent candidate keys; source stems are not stripped like test stems, and exactly one test-name marker is removed. A locally re-created untracked test is not a committed test candidate even if its path existed in HEAD. All candidates remain non-authoritative.

## EG-CI03B static target recipe preview

- `lightweight-targets --repo-root PROJECT --base BASE --head HEAD --config-source base` extends the existing affected Lightweight report, without changing `lightweight-plan`. It accepts only committed affected scope (no worktree/manual full/focused); explicit fork or deferred stage suppresses proposals. All input catalogs are preview data, not execution authority. No shell, process invocation of test runners, collection, imports, matrix, output-file writes, or readiness claim. The only subprocesses are existing read-only Git evidence calls.
- For an unambiguous existing regular committed test candidate, read the exact HEAD blob (size bounded to 256000 bytes) and record SHA256. Python pytest uses AST test declarations and a fixed file argv; unittest recognizes direct TestCase declarations and proposes restricted basename discovery, rejecting duplicate basenames under the discovery root and custom load_tests. These are static declaration checks, not proof of importability, actual collection, fixtures, assertions, or project runtime configuration.
- Node native tests require a committed package.json with a narrowly recognized node --test script, explicit matching path patterns, optional numeric test timeout, no pretest/posttest hooks, custom loaders, shell syntax, or arbitrary options. Generate a fixed direct Node argv rather than forwarding the npm script. This is manifest/path evidence, not proof of JS test discovery or runtime behavior. At CI03B, Jest/Vitest/TypeScript, Swift Package/Xcode and Shell still require separate verified framework mappings; no fallback to a full suite.
- Report `EG_CI_LIGHTWEIGHT_TARGET_PREVIEW_V1` has separate `target_proposals` and never treats them as selected lanes or coverage proof. Proposals carry recipe ID, cwd, argv data, HEAD, preview catalog SHA256 and blob hashes, static declarations, `execution_authority: NONE`, `runtime_discovery_verified: false` and `coverage_proven: false`. Limit to 64 distinct candidate tests, cache successful and failed target reads/proposals and the shared manifest per report. Exclude nonregular entries from test/blob candidates, including symlinks; retain their names only for boundary and discovery-ambiguity checks. Reject mismatched HEAD and nested Node package boundaries (including special-mode manifests); select the actual package root explicitly. An invalid/ambiguous target remains a diagnostic, not a test run. Actual trusted runner authority and runtime target validation are later gates.

## EG-CI03C1 Swift Package target preview

- The `swift-package` adapter can propose a target-scoped `swift test --filter '^Target\.'` recipe for a committed convention candidate under `Tests/Target/**`. It is not a file-scoped recipe. A complete, deliberately narrow literal `Package.swift` grammar must declare the same `.testTarget(name: "Target")`; optional literal platforms, library/executable products, empty external dependencies and simple target dependencies are accepted. No evaluation of the Swift manifest or test source occurs.
- Custom target paths, source/exclude settings, dynamic declarations, version-specific manifests, nested package boundaries, nonregular manifests, ambiguous target names and mismatched explicit target options require review. Test and manifest evidence are bound to HEAD and hashed. SwiftPM proposals add `target_scope: test-target` without changing existing Python/Node report fields; runtime discovery, coverage and execution authority remain false/NONE. A target-scoped proposal may encompass other tests in that target and still build dependencies; it is never evidence of actual collection. Unsupported encodings and line separators are rejected.
- Xcode, Shell, Jest/Vitest, complex SwiftPM manifests and runtime validation remain deferred. These proposals do not change accepted execution.

## EG-CI03C2 Xcode classic test-target preview

- The `swift-xcode` adapter requires explicit `adapter_options.project` (a direct child .xcodeproj of the adapter root), `scheme` (committed shared scheme) and `test_target` (literal unit-test target name). The preview reads the exact committed project.pbxproj and shared xcscheme as bounded data; no Xcode, plist conversion, shell, source imports or build scripts run. The Scheme must enable the exact target and bind it to the same project, product and configuration. Test plans, skipped/selected tests and ambiguous scheme overrides require review.
- Classic PBXProject → PBXNativeTarget → PBXSourcesBuildPhase → PBXBuildFile → PBXFileReference and PBXGroup parent chains must establish the candidate's literal source membership; synchronized target groups, custom source trees, conditional per-file build flags, source inclusion/exclusion settings, external build configurations, duplicate or escaped keys, cycles, and ambiguous paths fail closed. Evidence records committed test, project and scheme blob hashes and graph identifiers.
- The proposal is target-scoped (`xcodebuild -project ./Worker.xcodeproj -scheme Worker -configuration Debug -only-testing:WorkerTests test`), not a class-level discovery result or runnable guarantee. Destination, Runner and build settings are explicitly required at runtime; builds may still build dependencies and run other tests in the target. Existing Python/Node/SwiftPM proposal contracts remain unchanged. No runtime authority or coverage proof; class-level selection, test plans and newer synchronized project layouts need further verified support.

## EG-CI03C3 Jest / Vitest default-discovery preview

- The existing Node adapter recognizes exact `jest`, `jest --runInBand` or `vitest run` test scripts in committed package.json, with one literal direct dependency declaration (Jest 29–30, Vitest 1–4; exact or simple caret/tilde semver). No npm scripts, lifecycle hooks, downloads, config evaluation or test imports run. Custom test options/config files, workspace/ancestor package boundaries, dynamic dependency aliases and nonregular config names require review; existing native Node recipes remain unchanged.
- Jest proposes direct local-binary argv with `--runTestsByPath` for default JavaScript test naming. Vitest proposes a positional filename filter for default JS/TS test naming, explicitly labeled `file-filter`, not an exact selector. Known committed substring collisions, default excluded directory candidates, and ambiguous nested package boundaries block the proposal. Installed binaries, effective runtime configuration, actual discovery and coverage are unverified. Complex configs and Jest TypeScript transforms remain deferred.
- Evidence is tied to committed test and manifest blobs; preview authority remains NONE. See [Jest CLI](https://jestjs.io/docs/cli#--runtestsbypath) and [Vitest filtering](https://vitest.dev/guide/filtering.html). No workflow, consumer or execution contract change.

## EG-CI03C4 Shell / Bats explicit single-file target preview

- Shell is intentionally not auto-executable from filename or content. A convention candidate must have one selected V2 non-V0 focused/module/affected lane whose command is exactly `bash ./test_file.sh`, `sh ./test_file.sh`, or `bats ./test_file.bats` (a relative path containing a directory component is normalized; a bare basename is refused). Only the root adapter option is supported. The lane cwd must match adapter root, with no setup or prerequisites; the change must be matched by that same lane. No wrapper, flags, arbitrary script arguments, directory runner or fallback.
- Shell .sh candidates retain `test_*` / `*_test` naming. Bats .bats candidates under test/tests/selftests support the same names plus bare source-matched stems. A committed regular blob must have a matching literal interpreter shebang. No shell parse, script execution, Bats discovery, installation, source imports or assertion verification occurs. Missing/multiple lanes, mismatched shebang and ambiguous paths remain diagnostic. Committed file and catalog evidence bind the proposal; interpreter, runner and environment must be validated later.
- Proposal scope is test-file, with `declared_lane_id`; runtime discovery, coverage, and execution authority remain false/NONE. These proposals do not change actual test commands. Other shell frameworks (including shUnit2 without an explicit supported single-file runner), custom wrappers and setup-dependent lanes need further mappings.

## EG-CI04A affected coverage audit (read-only)

Run `python3 <SKILL_DIR>/scripts/ci-router.py coverage-audit --repo-root PROJECT --base BASE --head HEAD --stage ready` with a committed V2 catalog (default base; explicit head or config ref is inspection only). The report is `EG_CI_COVERAGE_AUDIT_PREVIEW_V1`. Local-file/worktree, manual scopes, artifact and GitHub output, execution flags and V1 catalogs are rejected. Only stdout JSON is produced. The catalog is a regular committed file; its reference, SHA256, comparison to the committed HEAD catalog, and catalog changes in the diff are reported. Head-catalog JSON absence/parse errors and catalog drift require review; matching bytes do not establish trust or semantic validity. Head-source inspection always requires review outside deferred stages.

- Reuse the existing affected planner and selected lane filter/reason evidence. For each changed path, each impacted Domain (owner or one-hop contract consumer), and each Git status, report declared lanes meeting the minimum level and lower-level matches separately. Unresolved changes, ordinary documentation candidates, deferred stages and empty diffs are distinct; prerequisites or globally matched lanes do not establish owned Domain coverage. Keep raw Git change events, deletion/nonregular flags, lane evidence, exclusions and mapping issues. Counts distinguish paths from individual coverage obligations. `DECLARED_COVERED` means routing declaration evidence only, not an assertion or runtime PASS.
- Lightweight static recipe candidates are reported separately with file and blob evidence, and never satisfy a missing routing obligation. No candidate argv is exposed by this audit. Domain and lightweight share the same audit contract. Runtime coverage and test validity remain UNVERIFIED even with all declarations covered.
- Compare identical declared invocation fields as review hints, and inspect explicit supersedes edges for missing sufficient obligations, missing matched units (including below-minimum or opted-in docs), selected prerequisite dependencies and absent obligations. Samples are bounded; no semantic equivalence, transitive substitution or pruning is inferred. Duplicate declarations can still differ in actual setup, behavior, execution context or assertions. `pruned_lane_ids` is always empty.
- `audit_status` is DEFERRED, REVIEW_REQUIRED, NO_CHANGED_PATHS or DECLARATIONS_ONLY. A successful command exit only means report generation succeeded; never a readiness gate. `test_status: NOT_RUN`, `execution_authority: NONE`, `execution_allowed: false`, `review_required: true`, `full_suite_claim: false` remain invariant.

## EG-CI04B1 reported runtime execution audit (read-only)

First run `coverage-audit --repo-root PROJECT --base BASE --head HEAD --stage ready` and retain its `audit_sha256`. This hash binds the canonical JSON of the complete recomputed report, excluding the hash field itself (sorted keys, compact separators, ASCII escapes). Run `runtime-audit` with the same arguments and a bounded UTF-8 JSON evidence envelope on stdin. No report files are opened by the router; stdout is the only output. The envelope shape is:

```json
{
  "contract": "EG_CI_RUNTIME_EVIDENCE_INPUT_V1",
  "audit_sha256": "<coverage-audit hash>",
  "tested_head": "<exact committed HEAD>",
  "run_id": "host-run-123",
  "attempt": 1,
  "lanes": [
    {"id": "unit", "exit_code": 0, "junit_xml": "<testsuite tests=\"1\"><testcase name=\"example\"/></testsuite>"}
  ]
}
```

- Requires an internal, nondeferred affected preview, base-sourced catalog at the comparison base, identical catalog bytes at HEAD, and no changed catalog in the diff. A new HEAD, changed selection, wrong stage or changed audit digest invalidates the envelope. Synthetic PR merge-tree identity and independently accepted config refs are deferred until the trusted host integration. Caller-supplied run ID and attempt are labels, not verified run provenance or freshness; an old report can be relabeled by an untrusted caller. No CI readiness or runtime coverage claim may rely on this audit alone.
- Each selected Lane may supply one report with a claimed command exit code; absent Lane/report, unselected/duplicate Lane IDs, zero tests, entirely skipped, partly skipped, failures/errors, nonzero command exit and exit/report contradictions are distinguished. Identical report bytes supplied for multiple Lanes require review. Flat JUnit `testsuite` or `testsuites` containing flat suites are supported; counts are recalculated from testcase outcomes and supplied summaries must agree. Duplicate case identities, unsupported outcome attributes, nested suites, custom rerun elements, ambiguous outcomes, XML declarations/structures outside the narrow dialect, DTD/entities and excessive report sizes are rejected or diagnosed. JSON envelope is limited to 2 MB, each XML report to 512 KB and each Lane to 10,000 cases. No testcase names, assertion text or stdout/stderr content is included in output. This intentionally does not prove that a passing case made meaningful assertions.
- Output `EG_CI_RUNTIME_AUDIT_PREVIEW_V1` records per-Lane reported counts/status/digest and the routing audit status. Even `ALL_SELECTED_LANES_REPORT_NONEMPTY_PASS` means only consistent supplied reports. Evidence origin remains CALLER_SUPPLIED_UNVERIFIED, freshness_verified false, runtime_coverage/test_validity UNVERIFIED, test_status NOT_RUN, execution_authority NONE, execution_allowed false, review_required true, full_suite_claim false and pruned_lane_ids empty. Static or build-only lanes without a JUnit report require separate evidence rather than being treated as successful tests. CI04B2 will address source/line coverage evidence; trusted report collection and execution authority remain separate integration work. Accepted execution is outside this read-only audit.

## EG-CI04B2 reported changed-line coverage audit (read-only)

Run `line-audit` with the same committed arguments as `coverage-audit` and a normalized UTF-8 JSON envelope on stdin. Example shape (replace placeholders with actual committed identities):

```json
{
  "contract": "EG_CI_LINE_EVIDENCE_INPUT_V1",
  "runtime_evidence": {
    "contract": "EG_CI_RUNTIME_EVIDENCE_INPUT_V1",
    "audit_sha256": "<coverage-audit hash>",
    "tested_head": "<exact committed HEAD>",
    "run_id": "host-run-123", "attempt": 1,
    "lanes": [{"id": "unit", "exit_code": 0, "junit_xml": "<testsuite><testcase name=\"example\"/></testsuite>"}]
  },
  "lane_coverage": [{"id": "unit", "files": [
    {"path": "src/worker.py", "source_sha256": "<committed source SHA256>", "lines": [[2, 1], [3, 0]]}
  ]}]
}
```

- Reuse B1 binding and runtime report validation. Source inventory is recomputed from the exact HEAD and unique Git merge base; zero-context Git hunks use literal pathspecs, no external diff/textconv, no rename pairing and explicit algorithm/options. Added/deleted hunk bodies must match the committed blobs. Paths with ambiguous/unresolved classification, nonregular or unsupported text, removed files, no new-side lines, or exceeded budgets are reported separately, never deemed covered. Rename destinations use the conservative new-path diff (typically whole destination); deleted paths cannot be proved by new-side line hits. Source scope is implementation/public contract/shared runtime/security. The physical changed-line denominator includes comments and blanks; an absent report line is unknown, not automatically non-executable or uncovered. No branch or semantic assertion coverage is inferred.
- The normalized `lines` pairs are one-based physical HEAD line numbers and nonnegative hit counts; input paths and source hashes must match the committed changed source inventory. Duplicate paths/lanes/line numbers, out-of-range lines, stale hashes, unsupported source and unrelated file reports are rejected. The caller must normalize native coverage formats and filter to the changed-source inventory; format adapters and trusted collection are not introduced here. Limits: 64 attempted source paths, 10,000 lines/file, 20,000 changed lines and 20,000 supplied entries overall, existing 256 KB blob and 2 MB envelope limits. Obligation analysis is limited to 2 million path-line × declared-lane work units; over-budget obligations report null counts and require review. The canonical supplied envelope SHA256 is recorded for identity, not authenticity. Empty `lane_coverage` can inspect the source inventory without claiming any hits.
- Only declared lanes meeting the particular path/Domain/Git-status obligation, reporting nonempty all-pass JUnit, with non-reused JUnit bytes and eligible prerequisites contribute. Reported positive hits, explicit zero hits and missing line entries are separate counts. Overlap and per-lane unique-hit counts concern these reported changed-line sets only, never whole-suite equivalence. Failed, skipped, missing and dependency-blocked evidence cannot fill a gap. Even an all-hit report leaves runtime_coverage and test_validity UNVERIFIED, with origin CALLER_SUPPLIED_UNVERIFIED and freshness_verified false. No execution, readiness authority or pruning. The input's run ID and source digest can be fabricated; trusted host acquisition, exact tested merge-tree identity, framework-specific normalization and assertion quality are separate work. Accepted execution is outside this read-only audit.

## EG-CI04C explicit redundancy review (read-only)

Run `redundancy-audit` with the same committed arguments and normalized stdin envelope as `line-audit`. Recompute A/B1/B2 rather than trusting a caller-authored audit result. Output `EG_CI_REDUNDANCY_AUDIT_PREVIEW_V1` evaluates each explicit Catalog `supersedes` edge separately. Duplicate invocation declarations remain review hints, not implicit substitution edges.

- Both Lanes must be selected, the subordinate must not be a selected prerequisite, and A must report no affected-obligation or matched-unit gap and no unresolved routing review. All selected runtime reports must claim nonempty all-pass, with no reused JUnit report or ineligible prerequisites. Each subordinate-matched path must have B2 changed-source evidence, and the replacement must independently satisfy each subordinate obligation at the required tier. Missing/non-source/deleted/unsupported/over-budget paths and subordinate reports on paths outside its own matched paths require review.
- Compare exact positive hit sets on physical changed HEAD lines using the validated normalized reports. Both Lanes need an explicit entry for each compared line, at least one positive subordinate hit across compared paths, no subordinate hit lost to a replacement zero and no line reported zero by both. Unreported lines are not zero; another Lane's hits or a transitive supersedes chain cannot fill a pairwise gap. Budget: 2 million pair-line comparison units; over-budget pairs are blocked. Comparison is limited to reported changed lines and does not establish full-file, branch, deleted-side, test-identity or behavioral equivalence.
- A qualifying edge has status REPORTED_CHANGED_LINE_DOMINANCE_REVIEW and review_candidate true; it is a candidate for human investigation only. Every edge retains pruning_allowed false. No simultaneous removal, alternative execution matrix, automatic skip, trusted provenance, freshness, semantic equivalence or readiness claim is produced. Retained Lane IDs equal the selected set and pruned Lane IDs are always empty. Trusted host evidence, full relevant behavior/branch coverage, test identity and assertion equivalence, and an accepted pruning policy are still required before considering executable optimization.

## Accepted V2 plan and execution

```bash
python3 <SKILL_DIR>/scripts/ci-router.py accepted-plan --repo-root PROJECT \
  --trusted-ref auto --head HEAD_SHA --stage ready
python3 <SKILL_DIR>/scripts/ci-router.py accepted-run --repo-root PROJECT \
  --trusted-ref auto --head HEAD_SHA --stage ready \
  --expect-plan-sha256 PLAN_SHA256 --runner-label ubuntu-latest --collect-junit
```

Only committed affected ready/milestone scope is executable. The host-selected default remote tracking ref supplies accepted catalog and base; HEAD must be its committed descendant. Explicit base and config ref must agree. The plan contains only accepted lane declarations in dependency order. Mapping issues block all lane specs. NO_SELECTED_LANES is not a test pass. Canonical plan digest binds exact plan bytes and is not an execution token. Supply exact host-approved labels; repeat the flag for each label. Fork planning is read-only and local fork execution is refused.

Run recomputes the reviewed plan, validates labels, regular committed files, actual checkout HEAD and accepted ref, normal index flags and cleanliness including ignored/untracked files. It checks boundaries around each lane, stops on failure/drift, and never resets or cleans user files. Git checks are not byte attestation or a same-user sandbox. Use a separate trusted runtime and checkout. Exit 0 indicates selected commands succeeded or no lanes; 1 indicates incomplete or failed execution; 2 indicates rejected invocation. JUnit collection is explicit for local execution and mandatory for formal Hosted test lanes. V0 is non-test evidence.

Each V1–V3 test lane must explicitly support writing a fresh JUnit file at `EG_CI_JUNIT_PATH`. Run-local dependency directories use canonical paths on Darwin and Linux; absolute or escaping npm links remain rejected. The collector uses an external temp directory and bounded regular-file reads, rejects links, reused bytes, missing, invalid, empty, failed or unapproved skipped reports, and preserves counts/digests. Receipts are command-generated evidence, not independent test provenance. No implicit Full scope, pruning, release authorization or merge authority.

## Python report adapters and optional policy

### CI09B3 Python report adapter (initial strict mode)

The optional `scripts/ci-python-junit.py` supports explicit `pytest tests/test_file.py ...` and `unittest --pattern test_file.py` (or `test_*.py`) recipes under the project working directory. It uses the sibling pinned self unittest outcome collector, requires a fresh external `EG_CI_JUNIT_PATH` named junit.xml, and writes reports exclusively. Pytest runs the interpreter's module with explicit files, no cache provider, and an external temporary report; actual pytest exit status is preserved, and the accepted-run collector remains the independent strict report gate. Unittest records pass, failure, error and skip outcomes without allowing partial/all-skipped success. No arbitrary pytest options, dynamic glob expansion, or candidate selection is introduced. Tests exercise real unittest outcomes and synthetic pytest module argv/report transport, not real pytest compatibility. Real pytest on the downstream Mac environment, Remotion dynamic test selection, allowed-skip policy, and host distribution of the pinned adapter remain separate acceptance items. 

### CI09B3B1 bounded dynamic test recipe (strict report mode)

The same optional Python adapter supports `pytest-groups --accepted-base ACCEPTED_COMMIT_SHA --group 'test_*remotion*.py' --group 'test_*bridge*.py' --validate-json-examples`. This is a generic bounded group recipe: at most eight distinct immediate tests/ filename patterns, each nonempty, at most 512 unique regular test files, deterministic sorted union, optional nonempty immediate examples/*.json group with JSON parsing before execution. The exact host-supplied accepted commit must be an ancestor of the checked-out HEAD at the repository root. Each group is matched against both trees and HEAD matches are compared with actual directory entries; missing, extra uncommitted, nonregular or symlink matches fail. All accepted matching test and example paths must remain present, while newly committed matching paths are included. The original explicit-file recipe and strict JUnit collector remain unchanged. Only a trusted host may supply the accepted SHA and a trusted accepted lane may choose the group patterns . This adapter does not independently attest host provenance, checkout bytes, or collection of all test cases; those are separate migration/host review gates. A deletion or rename of an accepted matching path blocks this recipe until a new inventory is explicitly accepted. The synthetic pytest transport fixture is not real pytest/Remotion runtime acceptance.

The strict pytest adapter supports `--reject-xpass`; it uses isolated execution of the pinned helper, rejects incompatible flags and observed deselection, and preserves real exit status. The explicit standalone `python3 -B scripts/ci-pytest-junit-probe.py` checks real pytest behavior; it is not the default standard-library suite.

### CI09B3B2B2B explicit local allowed-skip execution gate

The accepted-run strict report gate remains the default. The host can additionally pass `--allow-policy-skips --skip-policy-adapter-digest SHA256` together with the existing reviewed policy digest, explicit condition flags and JUnit collection. This enables only the selected non-V0 policy lane. Its accepted catalog recipe must be rooted at the repository, have no setup steps, and declare `["python3","scripts/ci-python-junit.py","pytest","--reject-xpass",...]` with distinct explicit test files, or the bounded dynamic `pytest-groups --reject-xpass --accepted-base @accepted-base --group PATTERN` recipe (optional final --validate-json-examples). The router materializes the exact accepted base token, uses its own trusted interpreter and isolated external Governance adapter, and never executes a project-supplied adapter for this exception. The host reviews and supplies the bundle digest: SHA256 of compact sorted-key ASCII JSON mapping each of ci-python-junit.py, ci-pytest-strict.py and ci-unittest-junit.py to its byte SHA256. Bundle files must be regular, bounded and located outside the project; check before execution, immediately before the selected lane, and after that lane finishes.

Raw strict report status and counts are unchanged. The opt-in lane records policy_gate_status separately: POLICY_PARTIAL_SKIP_ACCEPTED only for a nonempty passing set with every skip exactly matched and exit zero; POLICY_NONEMPTY_PASS_ACCEPTED only when all policy cases are present and passed without other failures; otherwise POLICY_REVIEW_REQUIRED stops subsequent lanes. Missing/unknown cases, invalid/missing/repeated reports, XFAIL/XPASS, nonzero exit, all-skipped and zero-test reports never qualify. Other lanes remain strict. Every successful explicitly policy-enabled local run reports ALL_TEST_LANES_REPORT_POLICY_ACCEPTED, even when all tests pass, not ALL_TEST_LANES_REPORT_NONEMPTY_PASS. Strict Hosted Ready consumers intentionally do not accept this alternate status.

The explicit local opt-in is not a remote authorization or attestation. Host facts are declarations; the caller must establish them outside candidate execution and supply an isolated trusted Governance checkout and interpreter. The digest and Git checks are not a same-UID sandbox. No GitHub Ready authority is granted. Before an actual host enables this contract, verify condition acquisition, review the downstream catalog/policy, implement a matching opt-in receipt consumer and run the real pytest/Remotion pilot on its runner. The opt-in pytest guard also rejects any observed pytest_deselected event containing tests, including a filter that leaves both an authorized skip and a passing case. The real pytest probe covers that case. This detects reported deselection, not arbitrary suppression of collection or malicious plugin behavior; a host must still review collection controls and verify actual downstream scope. The added standard-library test exercises the real Git plan and collector with injected lane outcomes, not real downstream pytest.

For policy opt-in, the committed regular `.github/ci-skip-policy.json` must be unchanged across accepted base and tested HEAD. It declares `EG_SKIP_POLICY_V1`, one selected non-V0 lane, and unique exact classname/name/condition rules. A host supplies the reviewed blob digest and exact boolean conditions with `--skip-policy-preview-digest` and repeated `--skip-policy-condition`. False requires pass, true permits only that exact approved skip, and all-skipped/zero/untyped/XFAIL/XPASS/failure cases remain invalid. Without `--allow-policy-skips` the strict gate remains in force.

## Mac host and trusted runner

### CI09B4A macOS ARM64 host pilot

The separate `skills/ci-governance/scripts/ci-host-macos.py` entrypoint is a host-operated V2 pilot, not a Ready authority. Run it using an external, temporary Python venv with pytest 8/9, system site packages disabled, and `python -I -B`. It requires native Darwin arm64, separate trusted Governance and project checkouts, exact Governance/base/tested HEAD SHAs, a declared default branch, a separately owned runner temp root outside both checkouts, and four runner labels including self-hosted, macOS and ARM64. It does not install dependencies, discover runner pools, start services, or change GitHub settings. The pool label is a host declaration, not a remotely attested identity.

Default mode obtains a V2 accepted plan and checks its digest, Git boundaries, labels and accepted catalog. The caller must separately review both the plan and the host pilot binding, then explicitly supply `--execute --expect-plan-sha256 SHA256 --expect-pilot-sha256 SHA256` to run. The pilot digest covers the plan, Governance pin, checkout paths, runtime/runner labels, interpreter and venv paths, sanitized environment except the per-run temporary directory, expected policy/condition/adapter digests and inert gitlink allowlist. A change to any bound value requires fresh review. These are consistency checks, not an authentication mechanism or an attestation of installed dependency bytes. Unchanged inert submodule paths can be explicitly declared with repeated `--allow-inert-gitlink`. Only the accepted formal catalog at .github/ci-capabilities-v2.json is permitted. The child environment contains host PATH (with the selected venv first), basic locale/home settings and a fresh external temp directory; it does not inherit GitHub tokens/command-file paths, Python import overrides, pytest filtering variables or arbitrary project runtime variables. Real integration-specific environment provisioning remains a separate host/project responsibility.

Example plan-only invocation, with host-provided values:

```sh
"$VENV/bin/python" -I -B governance/skills/ci-governance/scripts/ci-host-macos.py \
  --project project --runner-temp "$RUNNER_TEMP" \
  --governance-sha "$GOVERNANCE_SHA" --base "$ACCEPTED_BASE" --head "$TESTED_HEAD" \
  --default-branch main --runner-label self-hosted --runner-label macOS \
  --runner-label ARM64 --runner-label "$APPROVED_POOL_LABEL"
```

For an explicitly reviewed single policy lane, pass `--policy-digest`, `--policy-adapter-digest` and exact repeated `--policy-condition ID=true|false` declarations. The host reads the accepted policy and computes the expected canonical policy and conditions digests before candidate execution. The shared receipt consistency checker remains strict by default; only a supplied matching policy binding allows the distinct policy-enabled result. It checks lane order, counts, raw report status, policy gate status, policy/request/report/adapter digest bindings, exact allowed skip count, exit code and uniqueness of report digests. A successful local receipt is not merge authorization. Governance checkout identity and cleanliness are checked before and after execution.

The receipt's host facts are local observations plus declarations, not a remote attestation or same-user sandbox. The caller must establish condition facts independently; this pilot does not yet provision or verify project-specific Remotion runtime settings. The Hosted Ready workflow remains strict. Standard-library tests cover the new consumer and use real Git/router subprocesses with a simulated runtime declaration; real native Mac acceptance is separate from Linux contract simulation.

The manual main-only `ci-macos-pilot.yml` requires exact owner-authorized first-attempt dispatch with expected SHA; the external runner-group policy remains authoritative. The native fixture covers strict formal pytest and explicitly allowed/denied skip policy paths. No new runner permissions or consumer migration is implied.

## Native Hosted and formal catalog maintenance

The central reusable workflow is immutable SHA-pinned, admits only the fixed optional hosted platform input (default Linux, optional ARM64 macOS) and no inherited secrets, verifies GitHub-hosted runtime and PR merge parents, uses a separate clean pinned Governance checkout, and passes only accepted formal catalog recipes to the router. The central `validate_accepted_v2_receipt` independently verifies plan digest, base/head/catalog identity, declared labels, lane order, command outcomes and report consistency. Forks emit `EG_CI_HOSTED_FORK_PLAN_V2` and return nonzero without execution. The self-hosted Mac pilot remains non-Ready. Hosted macOS platform support must pass native runtime acceptance before a consumer cutover; Xcode report adapters and private Runner adoption are separate obligations. Governance Ready requires native execution success and manual job skipped; manual scopes and preview packaging grant no Ready authority.

## Reviewed formal V2 catalog maintenance

For an existing accepted `.github/ci-capabilities-v2.json` change, a trusted local host may explicitly supply `--reviewed-catalog-sha256 <candidate-blob-sha256>` to both `accepted-plan` and `accepted-run`. The candidate catalog must be a regular committed V2 JSON object, match the reviewed digest, and pass committed inventory validation. Only accepted-base recipes are selected and executed, with the normal mapping, checkout, runner and plan-digest checks. The plan and receipt bind the candidate catalog digest and tested commit; receipt validation also requires the separately supplied reviewed digest. An unchanged catalog cannot use this opt-in. No candidate recipe is authorized by this operation; new recipes only become eligible after separate accepted-base review and acceptance. The formal Hosted and private macOS reusable workflows support the exact repository review declaration below at revisions implementing it; older pins retain their original behavior. The standalone host pilot remains a separate contract. This local maintenance capability is not an automatic Ready approval, signed review, or permission expansion.

## Formal V2 reviewed catalog declaration

A repository administrator may set `EG_V2_CATALOG_REVIEW` to `BASE_SHA:PR_HEAD_SHA:CATALOG_SHA256` after reviewing the exact proposed catalog. The pinned reusable workflow reads this repository variable, not caller-supplied inputs. The host reconciles the merge parents, matches the declaration against both base and PR head, and sends the digest only to the existing reviewed maintenance interface. The accepted-base recipes remain the sole selected commands. A stale declaration cannot authorize another change; malformed or mismatched applicable declarations fail closed. Remove the variable after use. This is a repository-level review declaration, not signed approval, independent provenance, or permission to run proposed recipes. Forks remain plan-only; private Mac execution still requires the exact admitted repository, event and external Runner Group authorization. The declaration does not grant execution privileges.

### Reviewed Node catalog retirement (one-time transition)

For an internal Ready PR retiring whole accepted native Node lanes, the router first emits a blocked `catalog_retirement` scope. Every explicit old `--file` target of a retired lane must be an actual regular tracked deletion (not a rename or partial removal), and no retained lane may require it. This initial support is limited to lightweight Node catalogs with canonical native Node report recipes. Existing protected paths require retained accepted coverage; unrelated accepted mapping gaps remain blocked. Every surviving changed path must be routed by the reviewed candidate, and affected surviving paths must preserve the retired test depth. The scope binds exact base, tested merge tree, candidate catalog digest, retired targets, retained accepted lanes, candidate Ready lane inventory, complete tracked Node test inventory and eligible reviewed path obligations. `transition_blockers` must be empty.

An administrator may review **isolated Hosted execution** of the entire candidate inventory (actual native test reports with zero failures/cancellations/skips and successful command-only checks), inspect the scope and evidence, then use the existing repository review variable with a distinct discriminator:

```text
BASE_SHA:PR_HEAD_SHA:CATALOG_SHA256:retirement:TESTED_TREE_SHA:RUN_ID:RUN_ATTEMPT:ARTIFACT_ID:SCOPE_SHA256
```

The last five fields are also the local `--reviewed-retirement-evidence` argument to accepted-plan/run. Do not reuse an onboarding declaration or fabricate scope/run/artifact identifiers. Review actual isolated results against every required candidate lane and test. Retained accepted recipes alone execute on the persistent accepted runner; the retired lanes are distinguished in the scope and are not reported as executed or passed. The declaration is an administrator assertion, not a signature or automatic live artifact verification. It does not expand Runner admission, authorize candidate commands, grant merge authority or modify normal PR routing. A stale tree, digest, scope or declaration fails closed. Remove the declaration after use.

### First-module onboarding (reviewed isolated evidence)

For an internal PR adding genuinely new, previously unmapped regular paths, the reviewed catalog can expose a `catalog_onboarding` scope in the accepted-plan report. The ordinary three-field declaration does not waive these gaps. A repository administrator may extend the same declaration to eight fields only after reviewing isolated Hosted results for the exact tested merge tree and all enumerated paths/lanes:

```text
BASE_SHA:PR_HEAD_SHA:CATALOG_SHA256:TESTED_TREE_SHA:RUN_ID:RUN_ATTEMPT:ARTIFACT_ID:SCOPE_SHA256
```

The last five fields are also the argument to `--reviewed-onboarding-evidence` for local trusted accepted-plan/accepted-run maintenance. Use the scope digest produced by the router, not a manually invented digest. Review the actual run, attempt, artifact, native test reports and scope, including any additional independent test artifacts, before making the declaration. The reference is an administrator assertion, not a signature, live Actions API verification or independent provenance attestation. Stale tree/scope bindings, missing evidence, existing or renamed/copied paths, control/security/dependency changes and other unresolved mapping issues do not receive this exception. Eligible non-documentation paths require new candidate lanes with sufficient test depth, not command-only coverage; descriptive documentation has separate narrow eligibility. Accepted recipes and selected accepted lane IDs remain unchanged; proposed recipes never execute on the persistent accepted runner. The receipt distinguishes this reviewed evidence from executed accepted lanes and grants no merge authority. Remove the declaration after use; regenerate it if the reviewed identity changes. Older immutable pins do not gain this capability automatically.


The Ready-only starter currently pins `dd351010916238e381e76e38432da8415f6f5b4f`; this is an example baseline, not the current pin for every consumer. Inspect each production caller at its accepted revision, retain the full immutable pin and revalidate before updating it. VideoWorkflowLab retired its migration-only Runner Trust Shadow, Crosswalk and Pilot in cutover #175; keep historical references as evidence rather than reactivating those routes.

## Proportional self-governance and routing cost

The central catalog uses one V0 static lane and three disjoint unittest suites: router (V2), workflow/Skill contracts (V2), and packaging (V1). A shared dependency can select multiple suites; local-only changes do not trigger unrelated suites. Explicit manual `full` is the complete test suite; milestone and Ready use affected lanes, not blanket V3. The old accepted catalog still governs the migration PR itself. A single operation compiles and validates each catalog once; nested classification, plan and evidence functions share that operation-local result. Independent execution recomputes from committed bytes. No automatic pruning, no new approval boundary.

## macOS XCTest report adapter

`ci-xcode-junit.py --project App.xcodeproj --scheme App --only-testing AppTests/FooTests` is an explicit ARM64 macOS Debug XCTest recipe. Repeat `--only-testing` for distinct target/class pairs; use `--full` only for deliberately selected whole-scheme execution. Copy the reviewed adapter into the consumer repository and declare its exact command in the accepted catalog. The host supplies a fresh external `EG_CI_JUNIT_PATH`. Xcode writes a fresh result bundle and derived data outside the checkout. The adapter uses native `xcresulttool get test-results summary` and `tests` (Xcode 16+), reconciles counts and requested classes, and emits observed cases, not synthetic pass records. Unknown, empty, duplicate, incomplete, skipped or expected-failure results cannot pass strict execution. This initial adapter supports single-destination simple XCTest class/method results only; parameterized/multi-configuration reports require separate evidence. Build-only commands remain separate non-test evidence, not fabricated JUnit. No consumer cutover until real native Xcode acceptance.

Native acceptance: use the existing manual `Governance Contract Checks` workflow with `validation_scope=hosted-xcode` and packaging disabled. This selects a fixed public FloatTabs source revision, two XCTest classes on GitHub-hosted ARM64 macOS, and the same JUnit recount used by V2. It is a targeted runtime probe, not proof of every product lane or full hosted Ready execution. No Mac mini, product publishing or routine PR job is involved.

## Private Mac runner adoption

The private reusable workflow uses the same accepted-plan/run/receipt engine. At reviewed source revision [`fb62ce96`](https://github.com/Lost0rz-Lab/Engineering-Governance/commit/fb62ce96f8e7ae0cd6c4877aa6aad058989f60a2), the private profile admits exact repository identities for Merloom, VideoWorkflowLab, gift and LibreTV: internal default-branch Ready PRs and accepted-main manual scopes for all four; automatic accepted-main push only for Merloom. The VideoWorkflowLab profile preserves its existing internal Ready and main manual scopes, with no new automatic push run. It uses the same fixed group, a per-run Python 3.12 venv with the existing four package constraints, and the existing attempt-local worker/fixture cleanup. The host verifies the exact unchanged, uninitialized VoxCPM gitlink and reconciles its receipt; it never fetches or initializes the submodule. Actual consumer execution remains required before cutover. Other repositories require a reviewed supported profile before admission; a generic private caller is not authorized by this template. The fixed execution pool is `CI-Trusted` / `macmini-shared` on ARM64. Merloom's preinstalled Homebrew Python 3.12 is checked without sudo or CI installation. Do not grant arbitrary labels, caller commands or inherited secrets.

The [accepted Merloom caller](https://github.com/Lost0rz-Lab/Merloom/blob/14b5f70a6f15024bc244572a54403db96680b490/.github/workflows/ci.yml) is a real private Domain migration reference, not a generic drop-in caller. Its [Ready run](https://github.com/Lost0rz-Lab/Merloom/actions/runs/46401531935) executed six affected lanes on the actual shared Mac, including 670 passing native tests and a separate 3,697-test collection. The [post-merge main Push run](https://github.com/Lost0rz-Lab/Merloom/actions/runs/46402992460) independently executed the same six affected lanes, with 670 native cases passing and a separate 3,697-test collection. This evidence does not certify other consumers, release scope or manual event execution.

Before enabling a new consumer, verify the organization group allows the exact selected private repository and immutable reviewed reusable workflow pin, plus the intended native runner. Preserve existing authorized entries and independent release-runner access. Same-user persistent execution is not a sandbox. After the catalog and native execution are verified, no extra approval is needed for ordinary admitted owner PRs. Review changes to the profile or group policy separately; never infer admission from a source change.

## Native Node.js test report adapter

For Node 22 native `node:test` projects with tracked `tests/*.test.js`, copy the reviewed `ci-node-junit.py` into the consumer and declare `python3 -I -B <adapter> --npm-ci --file tests/example.test.js` (repeat `--file` for distinct files); `--full` explicitly selects the tracked flat inventory only. The adapter clones the exact tested commit into a disposable external checkout; optional `npm ci` runs there once. Per-file native JUnit runs use at most four workers, retain file/suite identities and nonzero exits, and normalize observed leaf cases to the existing flat JUnit contract. Nested parent tests are not additional leaf counts. Skips/todos do not pass strict verification. The original checkout is not changed; tracked modifications in the disposable checkout fail execution. This is not a sandbox. Node-native only: Jest/Vitest, TypeScript, custom npm scripts and mixed fixture semantics are not implicitly supported. Verify actual consumer selection, runtime and dependency behavior before changing its CI. Do not use an unconditional full scope for routine changes.

### Batched focused XCTest execution

For accepted `macos-26` focused lanes using the exact canonical recipe `python3 -I -B tools/ci/ci-xcode-junit.py --project App.xcodeproj --scheme App --only-testing AppTests/Class` (repeated class flags allowed), the router can coalesce adjacent compatible lanes. The adapter must match the pinned Governance adapter in both accepted base and tested checkout. Same project/scheme, no setup or prerequisites, disjoint target classes, at most 64 classes and a combined timeout of at most 120 minutes are required. Full, build-only, different-platform, skip-policy, incompatible or overlapping recipes retain ordinary execution. No route pruning or catalog mutation occurs. The actual combined JUnit report is recounted and partitioned by exact requested class, with unique per-lane report digests and a shared batch invocation digest/duration. A missing class, extra class, report conflict or nonzero native exit prevents acceptance. Logical lane count is not physical Xcode invocation count. The native batch path requires actual hosted acceptance before consumer cutover; simulated contract tests alone do not establish runtime acceptance.

### Run-scoped Python dependency reuse

The native host provides an external disposable `EG_CI_DEPENDENCY_ROOT` and exact `EG_CI_ACCEPTED_BASE` only to accepted execution (not plan-only or fork planning). A reviewed consumer can use `ci-python-env.py --requirements backend/ops_api/requirements.txt --script backend/tests/run_domain_suites.py --suite backend-platform` with its existing test environment variables. The helper installs ordinary package requirements plus pytest once per identical requirements bytes and Python runtime in the current host execution, then launches each selected suite in its own exact-SHA disposable checkout and independent process. The consumer script must resolve suite ownership from the explicit accepted base and emit its native JUnit to `EG_CI_JUNIT_PATH`; no report is synthesized. Failed installation is not reusable; the host removes the dependency root when execution returns. This is process/checkout isolation, not a sandbox or immutable environment. Do not use this for arbitrary local/direct/editable requirements, different installation semantics, browser setup, or persistent cross-run reuse. A real consumer execution is required before adopting it. Node workspace and Playwright setup are separate because their dependencies can be coupled to the working tree.

### Run-scoped Node workspace dependency template

For a reviewed Node 22/npm lockfile workspace, `ci-node-env.py -- <explicit command and arguments>` prepares one disposable exact-commit `npm ci --prefer-offline --no-audit --no-fund` template per native execution and Node/npm version. Each selected lane runs its own copy of that installed workspace, preserving relative workspace links without sharing mutable node_modules files or build outputs. Non-relocatable links, tracked source changes, failed install or command failures prevent acceptance. The command retains its original exit code and must generate its own native test report if required; this wrapper is not a report synthesizer or another router. It does not change the existing native node:test report adapter, authorize skip policies, combine builds, share browser state, or provide a sandbox. Real consumer testing must establish relocatability, report compatibility and whether copying is actually faster than repeated npm ci before cutover.


### Accepted main execution

The accepted router supports an explicit `--accepted-main` request for a committed current origin default-branch revision. Unlike a Ready PR, the accepted catalog commit is the tested main tip, and the affected comparison ancestor is independent. Ready/milestone requests require an explicit ancestor SHA. A manual focused request names one accepted lane and its prerequisites; release selects every release-eligible lane (a separate full lane is not required); none selects zero. Explicit scopes reject a comparison SHA, and a proposed catalog review is not applicable to an already accepted main revision. Plan and receipt bind scope, focused target, comparison base, accepted catalog commit and digest. The existing PR default remains unchanged; fork execution and uncommitted scopes remain unavailable. This describes the router contract; actual consumer main/manual execution must be verified separately.

The private reusable host maps Merloom Ready PR, default-branch push and manual scopes to this central router; VideoWorkflowLab, gift and LibreTV support Ready PR and accepted-main manual scopes only. Hosted profiles support accepted-main push and manual scopes at revisions implementing them. Existing pins and caller triggers govern actual consumer behavior; neither source support nor a merged cutover alone proves runtime acceptance. Merloom uses the existing CI-Trusted shared Mac profile and preinstalled ARM64 Homebrew Python 3.12 at `/opt/homebrew/opt/python@3.12/bin/python3.12`, with a longer job timeout to accommodate a deliberate release run. Provision the interpreter on the Runner outside CI; the workflow verifies version, architecture and SQLite autocommit, adds its versioned and unversioned binary paths for the job, and never requests sudo or installs a system Python package. Repository/Runner Group authorization is external and must be verified before the consumer uses this workflow. Do not silently fall back to a different runner or full-suite execution. An existing consumer caller retains authority until its cutover PR is merged.
