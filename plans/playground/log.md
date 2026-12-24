# Playground implementation

## 2026-12-24 phase 1 start

Opened on `phase/playground` in `.worktrees/playground` from trunk `b439d54`, Wiki `1c1d9b1`. Scope and exit criteria follow phase 1 of [the plan](plan.md). Begin with the read-only permission audit through the CLI, authenticated API and signed bot bridge. Baseline Ruff reported 116 findings and three files needing formatting. No live guild access or deployment.

## 2026-12-24 permission audit

Implemented the first phase 1 task on the worktree branch. The [preview](../../tests/fixtures/playground-permissions.json) binds the proposed destinations to the selected Playground slug. It preserves emoji hosting with egg gameplay omitted. Partial inventories block readiness. The audit covers configured destinations, text history, visible active threads and guild duties. Expand the inventory alongside the remaining feature gates. An audit pass alone does not authorize intake or prove audience safety.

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

## 2026-12-24 secondary guild retention

Guild menus commit `2a76244`, Wiki `51e5c6b`. Implemented an opt-in secondary-guild 30/90 policy, scoped daily cleanup, a signed inventory command and a 15-minute review window tied to the same restricted log destination. Default retention is indefinite. The primary guild is ineligible even with an explicit 30/90 setting. Only verified moderation deliveries can be removed from Discord by age. Previous logs without receipts are untouched.

- Tests yes. Full offline runner passed 1,449 unit, 205 component and 21 integration tests. Frozen-clock fixtures cover both cutoffs, edited timestamps, replay, missing provenance, original deletion, explicit purge, ID suppression, repeated expiry and other guilds. Development MongoDB exercised the real repositories and config round trip. Mock Discord posts cover members, other bots, unrelated messages, different channels and mismatched authors and dates.
- Import coverage yes. The integration suite caught a circular import when Starboard loaded before the scheduler. Moved repository loading into the retention accessor. Fresh-process import and the complete rerun passed. No new extension or predicate.
- Admin, config and docs yes. String IDs, review checks, disabled defaults, persistence, cache invalidation, reload, API and CLI tests included. New collections hold delivery receipts and removed board IDs. No existing records require a schema conversion. Migration rollback not applicable.
- Lint and format on new code yes. No new findings compared with the prior commit. Repository clean no, 113 baseline lint findings and two unrelated files needing formatting. Diff and scope checks yes. Production inventory, activation, live verification, landing, push and deployment no.

## 2026-12-24 phase 1 close

Closed locally in `ae76f46`, Wiki `f2ec007`, on `feature/playground`. The permission audit was rebased to `4df65ec` and published earlier. Intake, command menus and retention are local only. No trunk landing or live rollout is claimed.

The primary command definitions, activation failure, isolated reloads, excluded source paths and cleanup boundaries passed offline. Pycord's global-first sync and shallow group copies required explicit ordering and separate child objects. Reconciliation must stop on incomplete history to avoid treating unread messages as deleted. Keep the operator gate for the actual guild menus, log audience, inventory, storage notice and communication checks. No production settings were inspected or changed. The static primary and secondary roles and proposed channel IDs remain assumptions for that review.

Phase 2 can begin with the community settings, wording, board scoring and appearance work. Leave Playground's year lookup disabled until its Gregorian calendar is available. Publish the Wiki branch before the parent branch when authorized.

## 2026-12-24 phase 2 start

On feature/playground in .worktrees/playground at 1117ffb, phase 1 commit ae76f46 is an ancestor. Scope and exit checks follow phase 2 of [the plan](plan.md). Baseline 1,675 passing tests, 113 existing lint findings and two formatting differences. No live rollout.

## 2026-12-24 phase 2 verification

Integrated local trunk through `562010b` in `b0db8ff` and the matching Wiki through `9ce5065`. Retained the intake checks in background recovery and top messages. The primary command fixture follows the move from /cc to /stars leaderboard. Concurrent shared-credit changes and release 91.0.3 remain outside this verified revision.

- Tests yes. `uv run python scripts/run_tests.py -v` passed 1,468 unit, 219 component and 21 integration tests with the fixture config and local development MongoDB. The recovery fixture now supplies a readable guild text channel so the test reaches interruption and resume. Both preview and apply passed. Overlapping component runs caused a fixture timeout. The final run used one runner.
- Mock compensation yes. Real Pycord registration and extension imports passed. Current-command checks cover allowed and denied calls. Offline Discord doubles verified one avatar edit, both role targets, primary-only artwork, startup and manual emoji host selection, forbidden edits and rejected log sources. All seven weights, both solo super votes and the common egg score label passed. Real MongoDB separated votes and leaderboards and scoped presence counts.
- Config and admin yes. Guild document save, reload, restart, single-key removal and validation passed. Admin and CLI tests cover profile inspection, mutation, invalidation and reload. New admin routes and schema conversion not applicable. Egg gameplay and migration remain separate open backlog items.
- Documentation yes, Wiki `c33b3a4` and README. Packaged path checks yes. Both Dockerfile copy layouts loaded all three profiles from temporary trees after checking the ignore rules. Image build no. Automatic approval review rejected the scratch build over shared Docker state.
- Lint and format on changes yes. All 39 touched Python files formatted and no new Ruff diagnostics compared with the merge baseline. Repository clean no, 111 existing findings and two style guide formatting differences. Diff and scope checks yes. Discord, operator review, activation, push, deployment and trunk landing no.

## 2026-12-24 phase 2 close

Local implementation yes, `cd58e04` with Wiki `c33b3a4`. Landing and operator evidence no. Keep the board fixture disabled until the operator batch and verify the actual emoji host, channel audience, guild permissions and guild menus before opening. Publish the Wiki branch first when authorized. Phase 3 has not started.

## 2026-12-24 phase 3 start

Phase 2 published and verified on feature/playground at 82f00c9, Wiki c33b3a4. Phase 1 is an ancestor. Phase 3 in .worktrees/playground covers isolated clients, write authorization and bound search views. Exit checks follow plan.md. Baseline 1,708 passing tests, 111 Ruff findings and two formatting differences. No live requests.

## 2026-12-24 phase 3 verification

- Tests yes. The final `uv run python scripts/run_tests.py -v` passed 1,478 unit, 220 component and 21 integration tests against the fixture configuration and local development MongoDB. The repository test checks cursor movement against guild, endpoint, profile and invoker and prevents recreation of a removed view.
- Mock compensation yes. Pycord registration, extension imports and current-command allow and deny paths passed. The shared process test exercises both HTTP clients with intercepted requests, then closes and restores the views. The real guild reload closes only its session. Tests cover article URLs, thumbnails, random articles, pagination, legacy records, expiry on revocation, redirect rejection, failed login, mid-login revocation, isolated cookies, activity reactions and anonymous mutation refusals. Attu block and year update paths used offline fixtures.
- Configuration and admin yes. The existing Attu section supplies a primary-only binding. With no primary, the legacy login is unavailable. Guild settings roundtrip, validation, cache invalidation, reload and redaction passed. No new routes, slash command definitions or migration scripts. Rollback test not applicable. Legacy view rows without an endpoint expire on restore.
- Documentation yes. Wiki `e2a7325`, README and sample TOML cover installation permissions and reset behavior. Source check used the [public Wikipedia full-text response](https://en.wikipedia.org/w/rest.php/v1/search/page?q=Earth&limit=1). The title-only URL was unavailable through the web tool. Wikipedia ranks exact titles within full-text results, while Attu keeps both requests. No authenticated live requests.
- Lint and format on changes yes. All 27 touched Python files formatted. No new Ruff findings against phase 2. Repository clean no, 110 existing findings and two unrelated formatting differences. Scope, reference and diff checks yes. No unresolved phase blockers. No phase 3 push, trunk landing, operator rollout, Discord access or deployment.

## 2026-12-24 phase 3 close

Committed locally in `5ba30a5`, Wiki `e2a7325`. The installation path and account scope must travel with every saved search. The URL tests caught double encoding of previously escaped page keys. Keep the live guild menu and two-site pilot checks for rollout. Publish the Wiki first when authorized. Phase 4 remains unopened.

## 2026-12-24 phase 4 start

Published and verified phase 3 at 72acdeb and Wiki e2a7325. All dependencies are ancestors in .worktrees/playground. Phase 4 follows the calendar, reminders and offline batch checks in plan.md. Baseline 1,719 tests passed, 110 Ruff findings and two formatting differences. Operator gates remain pending.

## 2026-12-24 phase 4 verification

- Tests yes. The isolated offline runner passed all three suites with 1,489 unit, 221 component and 21 integration tests. After correcting the remaining PC suffix in the CLI epoch line the unit rerun passed 1,490 tests. Earlier failures came from mocks that supplied arbitrary calendar objects and cached channels before selection. The fixtures now select the calendar and reload names explicitly.
- Mock compensation yes. Real pycord menu registration covers extension and feature loading together, including the duplicate registration fix from trunk 8ccfdc0. Predicate tests cover both guild modes. Offline bridge and CLI rehearsal covers real admin routes, failed selection, permissions, patch and readback. No Discord requests.
- Storage and config yes. Real development MongoDB tests cover non-default calendar reload, delayed rollover, a crash before acknowledgement, seven receipts, the single greeting and recorded statistics. Migration and rollback not applicable, additive fields only.
- Admin yes. Existing routes validate the calendar and reject fixed-time mutations. Cache invalidation and reload covered. No new route or slash command. Documentation yes. Updated README, Wiki specs, architecture, operator batch and notice. Seven changed Wiki links checked. New backlog items not applicable.
- Lint and format on changes yes. All 32 changed Python files formatted and no new Ruff findings. Repository-wide clean no, 110 existing findings and formatting differences in docs/style/command_usage.md and docs/style/select_usage.md. Scope and diff checks yes.
- Offline gate yes. Operator verification no. No live command transition, external wiki pilot, Discord access, deployment or opening. Branch publication and landing for phase 4 pending.

## 2026-12-24 phase 4 offline close

Application 98d0e72 references Wiki c680dff. The opening batch is ready for operator review. Keep the plan active until the live checks and landing have evidence. Publish the Wiki before the parent when authorized.
