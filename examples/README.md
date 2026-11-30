# Examples

Examples are added only after validation against a real target project. Each example must identify its validation context, including the target project or an appropriately anonymized description, the relevant revision or observation date, and the scope that was checked.

Hypothetical examples must not be presented as validated project patterns.

## Validated private Domain cutover — Merloom

- Accepted consumer revision: [14b5f70a](https://github.com/Lost0rz-Lab/Merloom/commit/14b5f70a6f15024bc244572a54403db96680b490), [PR #802](https://github.com/Lost0rz-Lab/Merloom/pull/802), 2026-11-30.
- [Actual Ready run](https://github.com/Lost0rz-Lab/Merloom/actions/runs/46401531935): six selected lanes, 670 native cases passed, 3,697 tests collected separately; CI-Trusted ARM64 Mac, preinstalled Python 3.12. [Post-merge main Push](https://github.com/Lost0rz-Lab/Merloom/actions/runs/46402992460) also passed six affected lanes, with 670 native cases passing and 3,697 tests collected separately.
- One central V2 caller; accepted 39-lane Domain catalog; old ordinary V1 catalog and duplicated push matrix removed; independent Browser and Storefront specialist workflows retained. This is a reference for preserving obligations, not a recommendation to copy all 39 lanes.

## Standard onboarding starters

The [central operational reference](../skills/ci-governance/references/ci-routing.md) is authoritative for adoption. Its Lightweight and Domain JSON examples are declaration and synthetic routing fixtures, not validated standalone applications. Supply the actual consumer commands and verify real execution before cutover.

## Historical organization migration inventory — 2026-11-30 (pre-cutover snapshot)

Read-only default-branch tree and workflow inspection; this is a migration snapshot, not a runtime PASS or a permanent policy.

| Repository | Observed ordinary CI state | Retirement / next action |
| --- | --- | --- |
| Engineering-Governance | Native V2 | Standardize examples and remove obsolete active guidance; retain independent pilot for now. |
| Merloom | Native V2, cutover merged | Main Push passed; review two legacy deletion-path declarations only if they no longer protect reintroduction. |
| VideoWorkflowLab | V1 caller, V2 preview | Priority: full Domain V2. Retire migration-only Shadow/crosswalk/pilot and old ordinary executor at verified cutover. |
| gift | V1 caller | Priority: Lightweight V2; future template frontend, not another full Domain integration. Retire V1/preview at verified cutover. |
| LibreTV | Standalone CI, V2 preview/Shadow | Keep working independent CI and deploy obligations; no mandatory central migration. Review unused migration-only Shadow separately. |
| FloatTabs | V1 and duplicated push route | Priority: Lightweight V2; preserve native macOS tests, release/DMG and benchmark obligations. |
| RemoteOrbit | V1 and duplicated push route | Priority: Lightweight V2; replace old personal-repository pin and preserve necessary push/manual obligations. |
| CIrunner | Standalone CI, V2 preview/Shadow | Keep working independent CI; no mandatory central migration. Review unused migration-only Shadow separately. |
| BasicMemory-Deploy | Two standalone workflows | Keep independent CI if sufficient; no mandatory central migration. |
| MacsyZones | Standalone macOS acceptance | Keep working independent CI; no mandatory central migration. |
| VoxCPM-VoiceHub | No workflow in main tree | Defer; confirm active standalone maintenance before adding Lightweight CI. |
| Local-Agent-Bench | No workflow in main tree | Lightweight only if needed; not a priority cutover. |

A normalized declared runner/cwd/setup/command comparison across nine main-branch formal or preview catalogs (4 central, 39 Merloom, 21 + 21 VWL, 17 Gift, 1 LibreTV, 15 FloatTabs, 14 RemoteOrbit, 1 CIrunner lane entries) found no identical invocation tuples within a catalog. This is not proof of non-overlapping resolved test targets. Merloom retains two explicit retired-catalog path references; the file and old executor are absent. Keep deletion/reintroduction coverage until actual route review establishes it is redundant. Remaining V1 fallback declarations are consumer migration obligations, not a new central fallback.

Owner scope decision (2026-11-30): prioritize VideoWorkflowLab (Domain), FloatTabs and RemoteOrbit (Lightweight), and gift (Lightweight as a template frontend). Merloom is already complete. Other repositories default to Lightweight only if governance integration is useful; a sufficient independent CI does not need to migrate. Do not expand the rollout simply to make every repository identical. Batch by verified runtime profile and existing accepted catalog, not repository count. Do not delete historical pins or migration workflows before their consumers have an accepted replacement. Do not merge unrelated open product PRs for governance rollout.

## Organization rollout reconciliation — 2026-11-30 (post-cutover)

The six consumer cutover PRs below are merged. This records reviewed PR metadata, not a new tree-wide audit or blanket runtime PASS. Keep ordinary CI separate from independent release and specialist obligations.

| Repository | Merged cutover | Remaining verification / cleanup |
| --- | --- | --- |
| Merloom | [#802](https://github.com/Lost0rz-Lab/Merloom/pull/802) | [#808](https://github.com/Lost0rz-Lab/Merloom/pull/808) retired-path hygiene merged; [#810](https://github.com/Lost0rz-Lab/Merloom/pull/810) Keychain test fix needs native macOS CI. Earlier main push evidence remains scoped. |
| VideoWorkflowLab | [#175](https://github.com/Lost0rz-Lab/VideoWorkflowLab/pull/175) | [#176](https://github.com/Lost0rz-Lab/VideoWorkflowLab/pull/176) pending actual Ready validation; upstream inert gitlink fix [#188](https://github.com/Lost0rz-Lab/Engineering-Governance/pull/188) merged. |
| FloatTabs | [#234](https://github.com/Lost0rz-Lab/FloatTabs/pull/234) | [#235](https://github.com/Lost0rz-Lab/FloatTabs/pull/235) hygiene merged; record accepted-main native evidence separately. |
| RemoteOrbit | [#64](https://github.com/Lost0rz-Lab/RemoteOrbit/pull/64) | [#65](https://github.com/Lost0rz-Lab/RemoteOrbit/pull/65) hygiene merged and [Ready CI passed](https://github.com/Lost0rz-Lab/RemoteOrbit/actions/runs/46434583938); record accepted-main native evidence separately. |
| gift | [#254](https://github.com/Lost0rz-Lab/gift/pull/254) | [#255](https://github.com/Lost0rz-Lab/gift/pull/255) native browser repair merged; [#256](https://github.com/Lost0rz-Lab/gift/pull/256) route consolidation pending; verify changed recipes on accepted main after merge. |
| LibreTV | [#56](https://github.com/Lost0rz-Lab/LibreTV/pull/56) | Shadow retired; record focused accepted-main Node JUnit evidence and retain product/deployment obligations. |

CIrunner retains standalone CI. Its [#13](https://github.com/Lost0rz-Lab/CIrunner/pull/13) non-executing shadow inventory is not an accepted executable replacement; assess whether its migration-only artifacts still serve a purpose before retirement, without removing scanner coverage or ordinary CI. The previous scope decision for BasicMemory-Deploy, MacsyZones, VoxCPM-VoiceHub and Local-Agent-Bench remains unchanged; no mandatory migration. Engineering-Governance retains its independent pilot pending diagnostic-need review.

Final closure requires exact accepted-main execution evidence for the changed routes, a fresh organization tree/workflow and redundant-test ownership review, and external Runner Group authorization verification. Do not equate a successful accepted-base Ready run with execution of newly proposed catalog recipes. No new permission, runner profile, rollout obligation or release route is introduced by this inventory.
