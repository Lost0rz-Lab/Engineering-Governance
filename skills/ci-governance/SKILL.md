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

| Task need | Mode | Next reading |
| --- | --- | --- |
| Formal committed plan / explicitly authorized execution | `accepted-plan` / `accepted-run` | [ci-routing.md](references/ci-routing.md) |
| Domain or Lightweight inspection | `domain-plan` / `lightweight-plan` | [ci-routing.md](references/ci-routing.md) |
| Static candidate recipes | `lightweight-targets` | [ci-routing.md](references/ci-routing.md) |
| Classification | `preview` | [ci-routing.md](references/ci-routing.md) |
| Committed catalog inventory | `check-v2-catalog` | [ci-routing.md](references/ci-routing.md) |
| Coverage, runtime, line or redundancy evidence | corresponding `*-audit` mode | [ci-routing.md](references/ci-routing.md) |

`<SKILL_DIR>` means this Skill's directory.

- `python3 <SKILL_DIR>/scripts/ci-router.py check-v2-catalog --repo-root PROJECT --config-path .github/ci-capabilities-v2.json`
- `python3 <SKILL_DIR>/scripts/ci-router.py accepted-plan --repo-root PROJECT --trusted-ref auto --head HEAD --config-path .github/ci-capabilities-v2.json --stage ready`
- Use `accepted-run` only with an exact reviewed commit SHA, expected plan SHA256, host-approved runner labels, and explicit execution authority. Request JUnit evidence with `--collect-junit`; never interpret local receipts as merge authorization.
- For new callers use the SHA-pinned native V2 example; review and accept the catalog first. The sample catalog requires project-owned static and JUnit adapter scripts: customize paths and commands, then validate the committed inventory.
- Former V1 and Shadow installation instructions in historical records are not active onboarding guidance. Immutable existing consumer pins are not changed by central cleanup.
