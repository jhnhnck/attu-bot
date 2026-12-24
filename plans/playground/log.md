# Playground implementation

## 2026-12-24 phase 1 start

Opened on `phase/playground` in `.worktrees/playground` from trunk `b439d54`, Wiki `1c1d9b1`. Scope and exit criteria follow phase 1 of [the plan](plan.md). Begin with the read-only permission audit through the CLI, authenticated API and signed bot bridge. Baseline Ruff reported 116 findings and three files needing formatting. No live guild access or deployment.

## 2026-12-24 permission audit

Implemented the first phase 1 task on the worktree branch. The [preview](permissions.json) binds the proposed destinations to the selected Playground slug. It preserves emoji hosting with egg gameplay omitted. Partial inventories block readiness. The audit covers configured destinations, text history, visible active threads and guild duties. Expand the inventory alongside the remaining feature gates. An audit pass alone does not authorize intake or prove audience safety.

- Tests yes. Full offline runner passed 1,418 unit, 202 component and 21 integration tests. After adding three more inventory and hierarchy cases, all 1,421 unit tests passed. The preview validated with seven distinct markers and eight distinct exclusions.
- Mock compensation yes. Real Pycord channel overrides and role permissions supplement mocked transport. Signed bridge, authenticated admin and CLI tests exercise their own boundaries. No new extension or predicate.
- Admin API yes. Read-only route, string IDs, authorization, scope checks and validation covered. Mutation reload and invalidation, config persistence, migrations and new DB operations are not applicable.
- Documentation yes. README, Wiki architecture, feature page and plan updated. Diff and formatting checks on touched files passed. No new lint findings. Repository lint clean no. Baseline remains 116 findings including cmd.Cmd's do_EOF method, plus three unrelated files needing formatting.
- Local verification yes. Live guild checks, landing, push and deployment no. Phase 1 remains open for feature boundaries, safe intake, baseline fixtures and compatibility probes. No retention policy has been applied.

## 2026-12-24 guild intake and source visibility

Added a complete intake object, explicit opt-in outside the primary guild, guild-owned destination validation and an activation check using currently loaded targets plus the proposed exclusions. Reused one policy for incoming messages, attachments, history, inspection, board sources, queued posts and moderation events. Added a guild-scoped pin lookup and skipped year-link construction for an unset channel. Publication is conservative about private channels and stored forwards without verifiable origins. No historical cleanup or activation.

- Tests yes. Full offline runner passed 1,434 unit, 203 component and 21 integration tests. Existing fixtures now provide channel ownership and visibility. New cases cover exclusions, thread parents, missing access, blocked activation, replay after reload and a queued quote. No new command module or decorator.
- Config and DB yes. Two policies survive save, reload and fresh NovaConfig instances on the development database. API validation, reload, invalidation and string exclusion IDs tested. Migration and new routes not applicable.
- Docs and diff yes. Wiki configuration and feature pages updated. Touched formatting yes. New lint debt no. Repository lint clean no, 113 existing findings and three unrelated formatting differences. Local verification yes. Live verification, landing, push and deployment no.
- Remaining work includes the command transition and retention. Keep collection off until all rollout checks pass.

## 2026-12-24 guild menus

Intake commit `34c30cb`, Wiki `b54e852`. Captured the command definitions and wording from Pycord 2.8.1 in tests/fixtures/attu-commands.json. The default primary menu retains all 14 local roots plus global /ping. Other guilds get global /ping only until they explicitly enable year_lookup. Calendar wording is still PC. The bot registers /ping synchronously before connection, upserts it on connect, verifies guild responses and only then replaces global registrations. Failed startup sync exits before readiness. A reload failure reports the saved change and retries on the next reload.

- Tests yes. Full offline runner passed 1,439 unit, 203 component and 21 integration tests. All four menu tests passed after adding the reload retry case. The installed Pycord group copy shares children, so tests exercise cloned groups, current IDs, parent pointers, stale callbacks and the real extension list. Transport mocks prevent Discord access. The /w/ fixture preserved both action and REST paths. Live Wikipedia compatibility is unverified.
- Config, admin and predicate coverage yes. Opposite year_lookup values survived database reload and restart. Feature toggles save and reload through the existing API. No migration or new endpoint.
- Docs, diff and touched formatting yes. New lint findings no. Repository lint clean no, 113 existing findings and two unrelated formatting differences. Local verification yes. Live verification, landing, push and deployment no. Retention remains pending.
