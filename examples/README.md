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

## Organization rollout reconciliation — final release baseline

Six core consumers have merged native V2 cutovers. The following are observed execution receipts, not full-suite or deployment assertions. Business repositories retain ownership of their immutable pins and independent specialist checks.

| Repository | Mode / current lanes | Observed successful native execution |
| --- | --- | --- |
| Merloom | Domain / 39 | [main push 46467395863](https://github.com/Lost0rz-Lab/Merloom/actions/runs/46467395863), `f03d25ec10fb078a2af35bea302ccbc59a33faf0`, shared-01 |
| VideoWorkflowLab | Domain / 23 | [Ready 46479402994](https://github.com/Lost0rz-Lab/VideoWorkflowLab/actions/runs/46479402994), PR head `b98487f118aedff5c4441004161df7034689153a`, shared-01; earlier [accepted-main 46451183748](https://github.com/Lost0rz-Lab/VideoWorkflowLab/actions/runs/46451183748) |
| FloatTabs | Lightweight / 18 | [main 46451908081](https://github.com/Lost0rz-Lab/FloatTabs/actions/runs/46451908081), `1c047a40433d2e955c715b7acbba1286dae79e48`, Hosted |
| RemoteOrbit | Lightweight / 16 | [main 46454435915](https://github.com/Lost0rz-Lab/RemoteOrbit/actions/runs/46454435915), `0ba92ed7acda1ee1eb35a4ecd734e23180a18c11`, Hosted |
| gift | Lightweight / 18 | [main 46460132585](https://github.com/Lost0rz-Lab/gift/actions/runs/46460132585), `10c73eb718705e8c369076f1b62525eef23f7396`, shared-01 |
| LibreTV | Lightweight / 13 | [Ready 46468091662](https://github.com/Lost0rz-Lab/LibreTV/actions/runs/46468091662), PR head `a14e8982952ab6eb6b3fe1cc43a351e20633fa69`, shared-03; [#54](https://github.com/Lost0rz-Lab/LibreTV/pull/54) merged with separately reviewed Hosted onboarding evidence |

The read-only main-tree audit found no active legacy V1 catalog, Shadow or crosswalk workflow in these six consumers. Across the 127 current declared lanes, IDs are unique within each catalog and no identical runner/cwd/setup/command tuple was observed within a catalog. This is not proof of disjoint resolved test targets. Current accepted-main evidence for later business changes in VideoWorkflowLab and LibreTV is scoped separately; do not silently promote Ready evidence to a post-merge runtime result.

CIrunner remains standalone: [#14](https://github.com/Lost0rz-Lab/CIrunner/pull/14) retired migration-only Shadow; [#16](https://github.com/Lost0rz-Lab/CIrunner/pull/16) restored trusted shared self-validation. Operator group migration receipt shows CI-Trusted IDs 6/7/8, CI-Release ID 9 and empty Default. Actual shared execution: [CIrunner main 46475241376](https://github.com/Lost0rz-Lab/CIrunner/actions/runs/46475241376) shared-01; [VWL smoke 46478641601](https://github.com/Lost0rz-Lab/VideoWorkflowLab/actions/runs/46478641601) shared-02; [VWL smoke 46478654717](https://github.com/Lost0rz-Lab/VideoWorkflowLab/actions/runs/46478654717) shared-03. Dedicated Merloom runners remain separate. Group placement is not host capacity or automated release acceptance.

Formal [v0.13.0 release](https://github.com/Lost0rz-Lab/Engineering-Governance/releases/tag/v0.13.0) is bound to `dca579042d0e34bcdcc87f6ed1978a839e446390`; [full contracts 46479807825](https://github.com/Lost0rz-Lab/Engineering-Governance/actions/runs/46479807825) 201/201 PASS. Published ZIP SHA256 `108a2f8a1027e236bfb9199e7949f4318306b6596f7a0f1cdd23dd3c13d8ab32`. Marketplace synchronized by [#194](https://github.com/Lost0rz-Lab/Engineering-Governance/pull/194). Operator release was manual; actual CI-Release publication and installed-agent smoke remain separate unverified obligations. These observations are implementation self-checks, not independent audit approval.

BasicMemory-Deploy, MacsyZones, VoxCPM-VoiceHub and Local-Agent-Bench retain their existing scope; no mandatory adoption. No new permission, runner profile, rollout obligation or release route is introduced by this inventory.
