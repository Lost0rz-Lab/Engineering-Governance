# Native V2 CI routing

This is the active operational guide for the `v0.13.1` source contract. A source commit or manifest version does not prove a published plugin release: verify the matching GitHub Release, exact source SHA and artifact digest before installation. Consumer workflow pins are reviewed independently. Do not install legacy workflows from this tree.

## Adoption and trust boundary

Use one accepted catalog and one ordinary CI execution owner per repository. Keep product tests, report adapters, release jobs and runtime obligations project-owned. Do not copy another repository's lane count or private runner profile by default.

1. Inventory tracked paths, workflows, resolved test targets, prerequisites, native reports, push/manual/release obligations and runner constraints. `ci-router.py discover` supplies manifest hints, not execution evidence.
2. Choose Lightweight for a simple single application or Domain when independent ownership and contract consumers justify it. Starters are declarations, not runnable projects: provide project-owned scripts, paths and native adapters. Use only justified lanes and minimum depth; path overlap alone does not justify removing tests.
3. Accept the reviewed `.github/ci-capabilities-v2.json` on the default branch. Run `check-v2-catalog --repo-root PROJECT --config-ref COMMIT` against the exact committed inventory. It requires both Ready and milestone mapping coverage so V3-only paths cannot defer main-push failures. Compare Ready/milestone selections and applicable explicit scopes; verify native reports, not only plan parity.
4. Select a caller that preserves real obligations. The starter [SHA-pinned Hosted caller](../assets/examples/ci-caller.example.yml) is Ready-only; pin reusable workflow source to `8d8e05a78a522e3ffe7061f2dbcf4295fdf94c42` when using that reviewed starter. Newer Hosted callers may support accepted-main push and manual scopes. Establish private macOS repository, runner-group and event admission in its separately reviewed profile.
5. Switch the ordinary caller and retire superseded executor/catalog/Shadow in one reviewed cutover after catalog acceptance. Preserve independent provider, cross-repository, platform and release checks. Verify actual Ready execution and preserved main/manual paths; plan-only or collection-only success is not proof of test execution.

Review exact candidate bytes; commands come from the accepted baseline. A separate model is not required by the plugin. Onboarding adds no second router, permanent Shadow, recurring approval or routine audit jobs.

For reusable GitHub-hosted execution, an internal Ready PR may use an ephemeral candidate catalog only when the pinned host enables `--allow-hosted-candidate-catalog`: the PR head catalog must pass `check-v2-catalog` inventory probes for both Ready and milestone, and every selected lane must target exactly `ubuntu-latest` or `macos-26`. Its plan and receipt identify `HOSTED_INTERNAL_CANDIDATE_CATALOG`, bind the accepted-base and candidate digests, and carry no merge authority. Fork PRs remain `FORK_PLAN_ONLY`; private self-hosted Mac execution remains `ACCEPTED_BASE_ONLY` and retains its review requirement. A supplied applicable `EG_V2_CATALOG_REVIEW` digest is still checked.

### Domain catalog starter

Copy the JSON below to `.github/ci-capabilities-v2.json` and replace example paths and commands with the real project contract. It is a routing fixture, not a runnable project. Lightweight remains the default for single applications and template projects.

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

- Retire old catalogs, duplicate push matrices and legacy fallbacks only when the accepted V2 caller owns the same obligations.
- Treat crosswalk, Shadow, pilot and comparison jobs as migration evidence. Keep independent probes only for active diagnostic obligations.
- Compare normalized command, cwd, setup, runner, exact targets, stage and prerequisites. Preserve distinct assertions and cross-repository/provider checks.
- Record pins, selected lanes, native receipts, removed entrypoints, retained exceptions and main smoke result. Keep shared compatibility assets while an active consumer references them.

## Catalog and selection

`EG_CI_CAPABILITIES_V2` supports Domain mode with explicit ownership/contracts and Lightweight mode with adapters/options. Both share path and change-status predicates, V0–V3 verification depth, lane scope, stages, dependencies, command, runner, cwd and timeout. V0 is static verification; V1/V2/V3 are depth, not legacy executors. `BUILD_CONFIG` defaults to V1. Reviewed V1–V3 non-test commands may declare `evidence_kind: "command"`; V0 is implicit command-only and other lanes require native JUnit by default. Command-only lanes cannot claim test/line coverage, use skip policy or join Xcode test batches.

`full` scope is explicit, not an automatic fallback. `supersedes` is review evidence; accepted plans never automatically prune. `import_only_alternatives` may replace a V3 fanout only with reviewed same-runner V2 lanes, including collection and real test checks, when the committed import-only AST evidence proves an internal affected Ready/milestone change. Mixed changes and unmet coverage keep the original route.

## Proportional route maintenance

- Start from accepted-catalog jobs, resolved commands and actual targets. Path overlap alone does not prove duplicate execution.
- Give identical obligations one canonical lane while preserving path/status/Domain triggers, stage, depth and prerequisites. Preserve distinct contexts for partially overlapping suites.
- Name actual shared-infrastructure consumers with path-specific contract edges and integration triggers; avoid broad prerequisite wildcards.
- Use coverage and redundancy inspection on demand, not as extra routine Ready jobs. Do not automatically prune selected lanes or impose new gates.
- Local tests, formal accepted execution and read-only audits are distinct. Reuse exact-identity receipts and refresh evidence when identity or execution context changes.

## Accepted V2 plan, execution & accepted-main

`accepted-plan` selects only from the accepted committed catalog; `accepted-run` executes that reviewed plan on an explicitly authorized runner. Ordinary authorized local focused tests may run directly; only formal `accepted-run` needs an accepted committed plan. Example:

```sh
python3 <SKILL_DIR>/scripts/ci-router.py accepted-plan --repo-root PROJECT --trusted-ref auto --head HEAD --config-path .github/ci-capabilities-v2.json --stage ready
python3 <SKILL_DIR>/scripts/ci-router.py accepted-run --repo-root PROJECT --trusted-ref auto --head HEAD_SHA --config-path .github/ci-capabilities-v2.json --stage ready --expect-plan-sha256 PLAN_SHA256 --runner-label ubuntu-latest --collect-junit
```

Use `--accepted-main` only for a committed current origin default-branch revision. Ready/milestone plans require an explicit ancestor SHA. Focused scope names one accepted lane and prerequisites; release selects stage-eligible scope: full lanes (and their prerequisites) when present, or all non-focused release-eligible lanes otherwise (focused lanes are never pulled into release/full); none selects zero. Plans bind scope, target, comparison base, accepted catalog commit and digest. Fork execution and uncommitted scopes remain unavailable.

See [ci-audits-and-adapters.md](ci-audits-and-adapters.md) for static target previews, read-only audits, report adapters, opt-in skip policy, private Mac host profiles, and reviewed catalog onboarding/retirement transitions.
