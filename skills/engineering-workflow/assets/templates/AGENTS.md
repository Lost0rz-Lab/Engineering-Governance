# Project-specific engineering context

State this project's stable product/domain constraints, canonical code owners, and runtime/data safety rules. Keep sources and tests owned by the project.

Shared 3-tier Skill routing (`engineering-workflow`, `ci-governance`, `ui-design`, `architecture`, `incident-doctor`, `evidence-audit`, `codebase-context`) and host permission enforcement belong to the installed Engineering Governance plugin and execution host; do not copy global workflow rules here.

## Project ownership

- Product/domain facts:
- Canonical source/API/schema owners:
- Audit threat profile: <SERVICE_OR_UNTRUSTED_INPUT | SANDBOXED_APP> (plus project-specific real environment events):
- Runtime and data safety constraints:
- Relevant verification commands (or `.github/ci-capabilities-v2.json` pointer):
- Human acceptance or deployment constraints specific to this product:

Keep this file concise. Link authoritative project docs rather than repeating the plugin.
