# AttuBot / Doom Bot

Project overrides for the global Codex skills. The GitLab Wiki is canonical. Initialize the `docs/` submodule with `git submodule update --init -- docs` if absent. Check Wiki `trunk` for upstream edits before editing. Commit documentation in the submodule and stage its pointer in the parent. Publish the Wiki commit before sharing the parent commit. Wiki pushes require explicit permission. Architecture is in `docs/architecture.md`, configuration in `docs/config-system.md`, style guides in `docs/style/`, feature specs in `docs/features/`, backlog in `docs/to-do.md`, and bug log in `docs/bugs.md`.

## rules

1. Do not edit these rules unless the user explicitly requests an instruction change
2. Do not perform any interactions with Discord without asking
3. Do not push or deploy without being explicitly asked to
4. All `noqa` comments must include a valid reason

Report immediately and stop when a tool or app is missing, misconfigured, or malfunctioning; an unrelated bug surfaces; a file appears moved or deleted unexpectedly; or a build error occurs. Source instructions with retired paths are migration evidence, not permission to execute old workflows.

## skills and workflow

Use installed Codex skills for their respective tasks. Use `comment-style` for headers, `docker-commands` for container logs, and `feature-completion` for mock coverage. Keep pycord, FerretDB and MediaWiki conventions in the sections below.

- Canonical plan root: `plans/`; keep active plans, `archived/`, and each plan's `plan.md`, `log.md`, `bugs.md`, and `pre-mortem.md` in place. Do not start a parallel `docs/plans/` or `notes/plans/` tree
- Use `plan-create`, `pre-mortem` and `plan-manager` for planning, execution and closure. Use `feature-completion` for verification
- `plans/wave-state.json` is a schedule cache. Check plan status and evidence before updating it; its old `artifactUrl` is historical, not a publishing target. Record operator results, local verification, commit, and landing separately; require ancestry evidence before clearing a merge gate
- `plans/conflicts.md` is historical concurrency evidence. Preserve it; do not treat an old dispatch note as current ownership
- Commit complete task units without a confirmation gate, following global `commit-style`: feature implementation, tests, docs, config/assets, and relevant backlog updates together; fixes/patches with their regression coverage; refactors with every affected reference. Preserve unrelated edits
- Main checkout: `/home/jhn/Projects/doom-bot`, base branch `trunk`, not `prod`. There is no universal main-agent worktree requirement. Use `git worktree` under `.worktrees/<slug>/` when isolation is needed

When operating as a subagent, assume concurrent work. Do not modify shared Git state with checkout, reset, merge, rebase, or stash unless isolated in your own worktree based on `trunk`. Check for concurrent edits, prefer additive changes, and do not assume exclusive file ownership. Tests are allowed from your own worktree's venv. Subagents must never run Docker or other container tooling; ask the main agent to bring up test MongoDB if needed. This policy does not itself require delegation.

## completion checklist

Walk before reporting a feature, fix, or refactor done and before preparing its commit. Record a literal yes/no for each applicable obligation and finish applicable no items. Mark non-applicable categories explicitly. Instruction-only changes use diff, reference, scope, and skill validation; do not run the unrelated application suite for Markdown alone.

- Tests: new logic has unit tests in `tests/python/unit/`; repository methods/DB operations have component tests in `tests/python/component/`; application changes pass the full suite via `uv run python scripts/run_tests.py`
- Mock compensation: a new command module keeps `TestExtensionImports.test_extension_imports_cleanly` in `tests/python/unit/test_start_bot_loop.py` passing. The discovered extension list lives in `apps/bot/nova_core/client/__init__.py`. Direct callback tests bypass decorators; new predicates or new applications of predicates need true/false coverage in `tests/python/unit/test_util.py`
- Migrations: every new migration in `apps/bot/nova_core/client/migrations.py` has a backup/rollback path and rollback test in `tests/python/unit/test_migrations.py` before merging
- Config: new fields have a roundtrip test saving a non-default value and reloading through `NovaConfig.load_guild()` or the appropriate persistence consumer. Complete the tier-specific plumbing below
- Admin API: mutations trigger reload after save, guild config invalidates the cache, snowflakes are JSON strings, new routes are registered under `/admin`, and route unit tests are added
- Docs: changed behavior/storage updates its feature spec and `last_updated`; new slash commands/admin routes update `README.md` and the relevant `docs/architecture.md` tables; new stable features get a spec and links in `docs/home.md` and `docs/_sidebar.md`. Update backlog/bug records when relevant
- Lint: `uv run ruff check .` and `uv run ruff format --check .` are clean for touched source files; report pre-existing debt separately. Every suppression has a reason; no em-dashes in new text
- Final gate: all applicable obligations are satisfied; nothing pushed or deployed without explicit instruction. Local commits are authorized

When mocking decorators, lifecycle hooks, loaders, or other framework behavior, name what the mock hides, find its real compensating coverage, and add missing coverage in the same change. Document an otherwise non-obvious coverage relationship in the test docstring. Use the project's controlled-time fixtures (`freezegun`; harness timezone is UTC).

## configuration and persistence

- Tier 1: `.env` selects the config-file path; tier 2 TOML holds static secrets/startup values; tier 3 MongoDB holds per-guild operator-adjustable values
- Tier 2: add the field to the relevant model in `apps/bot/nova_core/config.py` and to `config/attu-bot.sample.toml`. Bump `__config_version__` in `apps/bot/nova_core/__init__.py` for incompatible TOML shape changes, not default-only edits. DB migrations bump `__schema__`; these versions represent different contracts
- Tier 3 has three mandatory steps: declare the field/default on `GuildConfigDocument` in `packages/shared-models/attu_models/documents.py`; declare the matching runtime field/default in `apps/bot/nova_core/config.py`; carry it through `NovaConfig.load_guild()` explicitly unless that nested model already hydrates with `**doc.<section>`. `extra='ignore'` silently drops undeclared document fields
- Use existing nova-admin commands for community setup and provide a single pasteable batch when multiple commands are needed. Do not add one-off or community-specific commands. If a capability is missing, add it as a reusable admin operation.
- The admin API patches dotted config keys generically; there is no legacy per-field web/form plumbing. Channel/role fields ending in `_channel` or `_id` use slug resolution. Feature gates also need an entry in `_FEATURE_FIELDS` in `apps/server/attu_server/api/admin/features.py`; consumers must read reloaded config rather than startup snapshots
- DB operations go through the existing repository classes in `packages/shared-models/attu_models/` or feature repositories. Document models describe stored data; runtime models add behavior and hydrate through their established conversion sites
- Stored rollover is `rollover_minutes` (integer minutes since midnight); `GuildEpoch` accepts the legacy `"17:00"` format via a model validator. Preserve legacy numeric coercions where stored values can return floats
- Admin mutations live in `apps/server/attu_server/api/admin/`, registered through `__init__.py` under the API-key-protected `/admin` router. Validate the resulting document before saving; raise useful `HTTPException` errors; return success dictionaries. Call `bridge.trigger_reload(...)` after save and `bridge.invalidate_guild_cache(guild_id)` for guild config
- Bot-side operations use the signed bridge router in `apps/bot/nova_core/bridge/router.py`, matching server routes in `api/admin/ops.py`, and `scripts/nova_admin.py` subcommands. Inspect HMAC/`X-Hub-Signature-256` when bridge auth fails; `/health` provides a passive health endpoint
- Never return raw validation input, exception text, or secrets to users. Validation error structures can include credentials; redact secret-bearing responses and diagnostics

## bot and review pitfalls

- Import `bot`, `config`, and `db` directly from `nova_core.client.core`; `nova_core/__init__.py` does not re-export them. Patch their real definitions in tests
- Use `@commands.check(predicate)` from `discord.ext.commands`; `discord.commands.check` does not exist. Predicates live in `apps/bot/nova_core/client/util.py`. Check authorized guilds before acting; `config.guild(id)` raises `UnauthorizedGuild` for unknown guilds
- New slash command modules are pycord extensions with synchronous `setup(bot)` registering a `SlashCommandGroup`. Use the existing bot, intents, and loader; feature toggles gate behavior rather than implying unloaded extensions
- `/ping` is startup-critical: register synchronously in `_register_core_commands()` in `apps/bot/nova_core/client/__init__.py` before connecting. Never move it into `loader.py`'s `load_base`/`load_all` pipeline that runs from `on_ready`; a later failed sync can leave it missing without crashing startup
- `bot.is_ready()` indicates gateway readiness, not completed app initialization. Respect `NovaConfig.wait_for_*` lifecycle gates and the current app initialization guard. Import-time listeners require the module to be imported. Do not add startup-critical wiring to `on_ready` without examining cache and sync ordering
- New tasks extend `BaseTask` and use `TaskScheduler`; never create background tasks at module import. Register bot tasks only in the bot process; cross-process persistent state/locks must be scoped by target
- Callback-bearing persistent views need stable custom IDs and startup `bot.add_view(...)` rebinding. Follow invoker checks, dynamic rebuilds, and timeout cleanup in the existing wiki/egg views. Prefer `make_embed(...)` from `nova_core.client.embeds` for guild color and UTC timestamp
- Check bot-as-actor cases in modlog/starboard/reactions; suppress self-echo and cascade behavior. Relayed user content uses `discord.AllowedMentions.none()`
- Snowflakes exceed JavaScript's safe integer range; use strings across JSON and browser boundaries, never `parseInt`/`Number()` for IDs
- Use `config.paths.assets`, not relative asset paths. `/usr/local/bin/resvg` is required at bot startup and supplied by the Docker image
- `TEST_MODE` exits after ready without the restart delay and skips migrations; it does not prove production startup paths ran. Keep tests offline from Discord
- `wip/` is scratch space excluded from lint/type checks
- Current dependencies use py-cord 2.x and Pydantic v2; check `pyproject.toml` and `uv.lock` before applying version-specific guidance. Verify API behavior after upgrades rather than treating source skill version snapshots as current facts

## messages and source style

- American English, brief statements, spaces for indentation, semicolons or regular dashes; never em-dashes or extraneous punctuation
- Source comments are lowercase except case-sensitive names/acronyms where unclear. Reuse `comment-style`; `noqa` format is `# noqa: CODE - specific reason`
- New source files use SPDX `Apache-2.0` from `LICENSE`. Python gets a lowercase one-line breadcrumb docstring with `|` and a final period; derive the dotted import path from the actual workspace package (`nova_core`, `attu_server`, `attu_models`, `attu_wiki`, `attu_logging`), not retired `doombot` names. `__init__.py` uses its package path; tests follow existing `tests.unit.<module>` conventions. JS/TS are SPDX-only; shell puts shebang first
- Use `structlog.stdlib.get_logger(__name__)` after `attu_logging.configure()`. Log levels: debug for internals/wire, info for operator state changes, warning for degraded/skipped work, error for failed operations, critical for process exit. Use `warning`/`critical`, not deprecated aliases; critical messages name the exit. In an exception handler attach traceback via `logger.exception(...)` or `exc_info`
- Logs are lowercase, no terminal punctuation, f-strings with relevant values. Proper names/`PC` and bracket context may retain case. Prefer readable guild/channel/user names over raw IDs; per-guild prefix `[{cfg!s}]` or `[{guild!s}]`; mutations show `old=... new=...`; counts show `loaded [N] things`. Completion logs report resulting state. Never drop diagnostic facts for brevity or log a failure twice
- Below warning goes to stdout; warning and above to stderr. Error webhook calls are explicit, not implied by severity. Preserve required machine-consumed context fields
- Discord prose starts lowercase; embed titles/field names are Title Case. Years are `7 PC`/`9 TT`, never `Year 7 PC`, except `format_year_line()` remains compatible with historical marker headers. Errors/validation failures are ephemeral; successes are public
- Bot responses are casual and personable. For errors, name the failed subject/constraint without a `Failed:` prefix or required emoji. Keep exceptions in logs/webhooks, never in Discord responses. Bot-owned failures can use first person; invalid input states the constraint; permission refusals may be cheeky. Keep one clause unless an otherwise undiscoverable remedy is needed
- Match energy to stakes: playful personal commands may be loud, ordinary mutations plain, destructive/shared timeline operations quiet and explicit about what changed or was lost. Preserve the sanctioned `/time advance` response
- Custom emojis come from `ui_emoji(name)`, never hardcoded IDs: `rockball` for cheeky refusals, `rockball_player` for failure/empty results, `crackerpeaty` for possessive refusal, `tieteran_wave` for wiki reaction activity. Emoji are sparse affect; never put them inside error reasons
- Slash command/group/option help is lowercase, imperative, no trailing punctuation, at most 100 characters. Describe effects; options explain bounds/format/defaults; mark `(admin only)` once on the group. Never expose phase/stub implementation details in help
- For embeds, buttons, views, selects, and command output read the applicable `docs/style/command_usage.md`, `embed_usage.md`, `button_usage.md`, `view_usage.md`, and `select_usage.md`

## containers, logs, and operations

Always pass a Compose file explicitly; `docker-compose.yml` is untracked and may be a personal symlink. Dev is `/home/jhn/Projects/doom-bot` with `docker-compose.dev.yml` (`doom-bot-dev`): `ferret`, `postgres`, `mongo`, `ferret-init`, `tests`; no bot service. Prod is `/srv/services/doom-bot` with `docker-compose.prod.yml` (`doom-bot`): `core`, `server`, `ferret`, `postgres`, `tests`.

- Primary tests: `uv run python scripts/run_tests.py` runs unit, component, and integration. Main agent can prepare `docker compose -f docker-compose.dev.yml up -d mongo`; venv component suites need a reachable DB and `TEST_DB_URL=mongodb://localhost:27017/doombot`. Preserve MongoDB's documented rseq override and raised `nofile` limit
- Docker tests: `docker compose -f docker-compose.dev.yml run --build --rm --quiet-build tests`; append `scripts/run_tests.py` only with extra flags. The runner covers all three suites. `run tests` activates its profile; `up tests` needs `--profile tests`
- `tests/conftest.py` defaults to `tests/fixtures/test-attu-bot.toml` and rewrites a temporary fixture database URL for `TEST_DB_URL`; a real `ATTU_CONFIG_FILE` is not rewritten. Integration uses TOML, so verify both suites reach the same DB. Docker tests depend on `ferret`, bypass seed loading, and create their own data
- Dev Postgres uses `tmpfs`; prod uses external `doom-bot_postgres_data`. Worktrees do not isolate containers/volumes. Build stages are defined in `apps/bot/Dockerfile` (`builder`, `git-info`, `doombox`, `tester`); server has its own `apps/server/Dockerfile`. Inspect all pinned mongodb-database-tools occurrences when changing its version
- Deployment is owned by `scripts/deploy.py`, operating from `trunk`, with config snapshots, merge/tag/test/restart/health/push and rollback behavior. Read it before use; require explicit deployment authorization. Snapshot the current config tag before a TOML format migration; reverting needs that tag's config. No manual prod worktree edits or force pushes; a sanctioned deploy revert still requires explicit authorization for its destructive effects
- `scripts/restore.sh` performs a destructive restore after stopping `core` and `server`; `scripts/create_dev_seed.sh` stages a stripped backup at `apps/bot/assets/doombot-seed/`; `scripts/ferret_init.sh` is container-owned seed restoration; `scripts/migrate_server.zsh` owns host migration. Never run these just to validate instructions. `scripts/coverage_report.py` formats coverage into the backlog
- Log reads default to prod unless specified; `core`/`server` containers are `doom-bot-core-1`/`doom-bot-server-1`, using journald. Use the explicit prod Compose file or `journalctl CONTAINER_NAME=doom-bot-core-1 ... -o cat`. Never exec into production without explicit authorization
- `LOG_FORMAT` console/unset uses forced ANSI; JSON uses structured records. Docker `--no-color` does not strip application ANSI; use global `docker-commands` parsing recipes and preserve tracebacks. Changing log format/debug and restarting prod is a deployment change. Noisy library logger pins may override `LOG_LEVEL`; inspect `_setup_discord_logging` and `attu_logging/config.py`

## ferretdb compatibility overrides

FerretDB/DocumentDB remains active until the `plans/mongo-cutover/` work is verified and landed. Read each plan's status table for current progress; migration alone changes no phase state. `ferret:latest` is mutable; the DocumentDB tag in Compose is `17-0.107.0-ferretdb-2.7.0`. Confirm actual versions before revising restrictions.

- Preserve existing avoidance of multi-document transactions, change streams, and `collection.bulk_write`. Sessions do not imply transactions. Reverify capabilities and driver wire behavior before changing these constraints; `bulk_write()` and the wire `bulkWrite` command are distinct
- Cross-process config reload uses the signed bridge, not the retired signal-polling collection
- Do not add unique indexes to large/hot populated collections without assessing row count and rollout locks. Small existing unique-index collections follow their established pattern. Stable-ID upserts/retries must retain existing safety properties
- Unix integer timestamps do not support TTL expiration. Keep explicit cleanup such as `WikiViewRepository.delete_expired()` until BSON date storage and all consumers change together
- Verify hashed/wildcard/geospatial/text index behavior and any new operator against current compatibility docs; preserve working aggregations, compound indexes, and seed BSON round trips. Match `OperationFailure.code`, not exact server error text
- Test uncertain query behavior only in an owned dev fixture, respecting container ownership; do not assume a tmpfs service is unused by other work

## wiki overrides

For `packages/attu-wiki/attu_wiki/` and `apps/bot/nova_core/commands/wiki.py`, follow these MediaWiki API rules. Configured wiki is `attuproject.org`; read the endpoint/auth model and sample TOML for current settings, never credentials. The source recorded MediaWiki 1.44.5 on 2026-05-04; this is historical evidence, not a current server probe.

- Action mount is `/api.php`, REST mount `/rest.php/v1`; do not substitute Wikimedia paths. Existing REST usage is page/title search; other operations use action API. Pin JSON/formatversion 2 on new calls and handle continuation envelopes
- `WikiClient` shares one `httpx.AsyncClient` across sub-APIs. Existing authentication is initiated by `/wiki block`; new writes must establish a session before fetching CSRF. Preserve last-field token ordering in form payloads
- `PagesApi.get_with_revision()` supplies content, revision ID/timestamp, and categories. Existing `edit` lacks conflict parameters; new concurrent write paths need conflict detection and bounded re-fetch/reapply rather than overwriting new content
- Preserve `AdminApi.block`'s existing three-attempt, three-second retry policy unless intentionally changing it with evidence. Respect API errors inside HTTP 200 responses and server delays
- REST search results are manually truncated; excerpts contain highlight markup. Section splitting is a future consumer pattern, not current ingestion. Removed chat configuration/namespaces must not be revived by migration
- Keep wiki writes/admin actions out of research and tests. Public read-only API calls may verify response shapes; live mutations require an explicit request. Discord restrictions still apply

## backlog and documentation cleanup

Use the existing pair directly; no missing `to-do` skill is required. `docs/to-do.md` holds forward work; `docs/bugs.md` holds defects. Keep existing headings/topic groups, lowercase prose, and ISO dates for new records; preserve old date formats in historical records.

- Open to-do: ``- ⭕ `priority` `effort` description``; priority tags are `high priority`, `medium priority`, `low priority`, `future idea`; effort tags are `no effort`, `low effort`, `medium effort`, `high effort`, `very high effort`
- Open bug: ``- ⭕ `bug` path:line description``; triaged format is `- [severity] title → disposition · note`, with severity blocker/important/nit and disposition fix-now/fix-in-phase-N/defer/won't-fix. Blockers cannot be deferred; won't-fix needs a reason. Triage classifies, not fixes
- Closed items move to `completed tasks` or `resolved`, replace the open marker with ``- 🔴 `YYYY-MM-DD` description``, strip work tags, sort chronologically, and increment `total_completed`/`total_resolved`. Update the final metadata's `last_updated` on content changes. Recurring items stay in `meta` without one-shot markers
- Carried plan items retain provenance `carried from plan: <slug> (<date>)`; inspect clusters for a common root cause before triage. Do not invent missing logs or mark deferred work complete
- For docs cleanup, old `agents.md`/`notes/agents.md` rule references go to `AGENTS.md`, architecture references to `docs/architecture.md`, config to `docs/config-system.md`, features to their spec. Old `doom_bot/` paths map to actual monorepo packages; verify every target
- Deleted `docs/dev/` guides have no direct replacement: local development is in `README.md`, process/state in `plans/`. Removed `docs/.meta.md` conventions are covered above. Preserve historical coverage/plan logs and valid code examples; navigation edits are a separate task
