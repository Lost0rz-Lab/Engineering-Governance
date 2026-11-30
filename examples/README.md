# Examples

Examples are added only after validation against a real target project. Each example must identify its validation context, including the target project or an appropriately anonymized description, the relevant revision or observation date, and the scope that was checked.

Hypothetical examples must not be presented as validated project patterns.

## Validated private Domain cutover — Merloom

- Accepted consumer revision: [14b5f70a](https://github.com/Lost0rz-Lab/Merloom/commit/14b5f70a6f15024bc244572a54403db96680b490), [PR #802](https://github.com/Lost0rz-Lab/Merloom/pull/802), 2026-11-30.
- [Actual Ready run](https://github.com/Lost0rz-Lab/Merloom/actions/runs/46401531935): six selected lanes, 670 native cases passed, 3,697 tests collected separately; CI-Trusted ARM64 Mac, preinstalled Python 3.12. [Post-merge main Push](https://github.com/Lost0rz-Lab/Merloom/actions/runs/46402992460) also passed six affected lanes, with 670 native cases passing and 3,697 tests collected separately.
- One central V2 caller; accepted 39-lane Domain catalog; old ordinary V1 catalog and duplicated push matrix removed; independent Browser and Storefront specialist workflows retained. This is a reference for preserving obligations, not a recommendation to copy all 39 lanes.

## Standard onboarding starters

The [central operational reference](../skills/ci-governance/references/ci-routing.md) is authoritative for adoption. Its Lightweight and Domain JSON examples are declaration and synthetic routing fixtures, not validated standalone applications. Supply the actual consumer commands and verify real execution before cutover.

## Organization migration inventory — 2026-11-30

Read-only default-branch tree and workflow inspection; this is a migration snapshot, not a runtime PASS or a permanent policy.

| Repository | Observed ordinary CI state | Retirement / next action |
| --- | --- | --- |
| Engineering-Governance | Native V2 | Standardize examples and remove obsolete active guidance; retain independent pilot for now. |
| Merloom | Native V2, cutover merged | Main Push passed; review two legacy deletion-path declarations only if they no longer protect reintroduction. |
| VideoWorkflowLab | V1 caller, V2 preview | Accept native Domain catalog and retire trust Shadow, crosswalk, V2 migration pilot and old ordinary executor together; assess independent runner smoke. |
| gift | V1 caller | Accept Domain catalog; retire V1 and domain-preview workflow at cutover. |
| LibreTV | Standalone CI, V2 preview/Shadow | Accept native catalog; preserve main push and deploy obligations; retire migration Shadow and superseded ordinary CI. |
| FloatTabs | V1 and duplicated push route | Complete existing V2 Lightweight work; preserve release/DMG and benchmark obligations. |
| RemoteOrbit | V1 and duplicated push route | Replace old personal-repository pin with reviewed organization caller; preserve push/manual obligations. |
| CIrunner | Standalone CI, V2 preview/Shadow | Unify the project manifest/template with central adoption guidance; retire Shadow at cutover. |
| BasicMemory-Deploy | Two standalone workflows | Reconcile actual targets and event coverage, including open V2 preview work. |
| MacsyZones | Standalone macOS acceptance | Preserve native build and regression obligations through a Lightweight catalog. |
| VoxCPM-VoiceHub | No workflow in main tree | Confirm active standalone maintenance before adding CI. |
| Local-Agent-Bench | No workflow in main tree | Inventory real test commands and active PRs before adding Lightweight CI. |

A normalized declared runner/cwd/setup/command comparison across nine main-branch formal or preview catalogs (4 central, 39 Merloom, 21 + 21 VWL, 17 Gift, 1 LibreTV, 15 FloatTabs, 14 RemoteOrbit, 1 CIrunner lane entries) found no identical invocation tuples within a catalog. This is not proof of non-overlapping resolved test targets. Merloom retains two explicit retired-catalog path references; the file and old executor are absent. Keep deletion/reintroduction coverage until actual route review establishes it is redundant. Remaining V1 fallback declarations are consumer migration obligations, not a new central fallback.

Batch by verified runtime profile and existing accepted catalog, not repository count. Do not delete historical pins or migration workflows before their consumers have an accepted replacement. Do not merge unrelated open product PRs for governance rollout.
