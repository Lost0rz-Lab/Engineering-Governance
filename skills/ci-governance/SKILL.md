---
name: ci-governance
description: >-
  Native V2 CI test routing, committed affected-plan and explicit execution,
  Domain/Lightweight inspection, catalog hygiene and evidence audits
  (ci-router.py, .github/ci-capabilities-v2.json). Do not load for
  ordinary code fixes (engineering-workflow) or formal PR/release verdicts
  (evidence-audit).
---

# CI Governance

Route committed changes against the accepted V2 catalog. Candidate recipes never grant execution authority.

## Fast route

| Task need | Mode | Next reading |
| --- | --- | --- |
| Formal committed plan / explicitly authorized execution | `SELECT_AND_RUN` (`accepted-plan` / `accepted-run`) | **NONE (this file)** |
| Committed catalog inventory | `VALIDATE_CATALOG` (`check-v2-catalog`) | **NONE (this file)** |
| Adopt/configure; Domain or Lightweight plan; classification preview | `ONBOARD_OR_CONFIGURE` / `domain-plan` / `lightweight-plan` / `preview` | [ci-routing.md](references/ci-routing.md) |
| Static Lightweight target preview | `lightweight-targets` | [ci-audits-and-adapters.md](references/ci-audits-and-adapters.md) |
| Coverage, runtime, line or redundancy audit | `coverage-audit` / `runtime-audit` / `line-audit` / `redundancy-audit` (`*-audit`) | [ci-audits-and-adapters.md](references/ci-audits-and-adapters.md) |
| Report adapters, skip policy, or private Mac host profile | `adapters` / `skip-policy` / `host-profile` | [ci-audits-and-adapters.md](references/ci-audits-and-adapters.md) |

`<SKILL_DIR>` means this Skill's directory.

- `python3 <SKILL_DIR>/scripts/ci-router.py check-v2-catalog --repo-root PROJECT --config-path .github/ci-capabilities-v2.json`
- `python3 <SKILL_DIR>/scripts/ci-router.py accepted-plan --repo-root PROJECT --trusted-ref auto --head HEAD --config-path .github/ci-capabilities-v2.json --stage ready`
- `python3 <SKILL_DIR>/scripts/ci-router.py accepted-run --repo-root PROJECT --trusted-ref auto --head HEAD_SHA --config-path .github/ci-capabilities-v2.json --stage ready --expect-plan-sha256 PLAN_SHA256 --runner-label ubuntu-latest --collect-junit`

Ordinary authorized local focused tests may run directly. Only formal `accepted-run` needs an accepted committed plan. Never interpret local receipts as merge authorization. For uncommitted changes, V2 routing is preview-only; do not auto-commit to obtain an accepted plan.
