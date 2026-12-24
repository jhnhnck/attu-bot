# jhn's Playground

Planning only, 2026-12-24. Based on the [Playground proposal](../../docs/features/playground.md). Reviewed against application `d6cdf9e` and Wiki `8eaf157`. All implementation, operator checks and rollout remain pending.

## Decision

Use the proposed shared bot account with guild-specific command definitions and shared handlers. A second deployment isolates clients but needs another identity and duplicates operations. A single global menu with callback checks is cheaper but exposes the wrong options and descriptions. Keep the account-wide avatar, rotation schedule and egg-count presence shared. Scope content, permissions, destinations and persistent state by guild. Treat each feature flag as a runtime gate for handlers, listeners, scheduled jobs and admin operations. Reconcile guild menus when settings change and retire overlapping global registrations.

Deliver four independently verifiable changes. Preserve Attu defaults and existing Playground records throughout. Gate Playground collection and publication separately from emoji hosting. Require explicit opt-in after policy review, including for an already authorized Playground guild. The Rust delivery queue, moderation webhooks, bulk summaries and historical deletion are outside this plan.

## 1. Guild boundaries and safe intake (not started)

No dependencies. Capture Attu's command tree, wording, feature settings and representative outputs in offline fixtures. Trace the existing Playground guild configuration before selecting defaults, including its emoji hosting role. Preserve legacy Attu behavior without granting new or unidentified guilds Attu privileges.

- Carry settings through `GuildConfigDocument`, `GuildConfig`, `NovaConfig.load_guild()`, admin validation, reload and cache invalidation. Reject foreign channel and role IDs. Prove a complete path with a guild-specific year lookup and a gated message listener. Retain synchronous `/ping` and ensure a sync failure cannot silently remove Attu commands.
- Define a shared channel policy before enabling other features. Apply it to live messages, edits, threads and parents, attachments, startup and manual backfills, referenced messages, cached history, CCBoard snapshots and moderation transcripts. Check both source visibility and destination audience. Fail closed when permissions or origin cannot be resolved. Recheck queued work after reload.
- During phase 1, probe later assumptions offline. Compare generated guild menus with the installed pycord version, test a Wiki transport fixture under `/w/`, and project the first Gregorian year through the current link builder. Record what each needs before widening the implementation.

**Exit** In two guilds with overlapping users, save, reload and restart with opposite settings. Show the expected command trees, no duplicate globals and rejection of stale callbacks. Feed a unique excluded message through every path above, including a quoted reply from an allowed channel. Assert no new stored copy, attachment fetch, transcript or public output. Existing rows remain unchanged. Confirm a permitted Attu message still works.

## 2. Community features and appearance (not started)

Depends on 1. Reuse guild-scoped eggs, CCBoard and moderation handlers. Disable Playground legacy Starboard. Configure board channel, weights, threshold, bonus, points label, linked accounts and display names independently. Preserve bot-authored post IDs on edits. Restrict moderation logs and admin-only debug and maintenance actions.

- Move welcome, responses, reactions and streak wording into validated message keys. Resolve guild override, selected profile (`attu.toml` or `playground.toml`), then `default.toml`. Package `config/personalities/` in the runtime image despite the current Docker exclusion. Preserve Attu custom emoji, “weap” and “sweaps”. Keep permissions, eras and scoring separate. Support profile listing, preview, comparison, override and single-key reset through nova-admin.
- Configure one explicit `emoji_guild_id` for the five egg and six progress emojis in startup and manual sync. Compute one avatar color and apply each guild's own role. Gate icon and logo emoji updates separately. Leave Playground's icon and logo emoji untouched.

**Exit** Test the packaged profiles, invalid placeholders and live reset without restart. With the same member in both guilds, verify separate board votes, leaderboards, inventories, hatches, gifts and threads. Show one avatar rotation, two correct role targets, only Attu icon and logo updates and one stable emoji host with features toggled. Prove restricted logs cannot feed a public board.

## 3. Wiki isolation and persistent searches (not started)

Depends on 1. Can proceed independently of 2. Replace the singleton in `nova_core/wiki/__init__.py` with scoped clients. Bind private TOML credential profiles to authorized guilds and exact installation URLs. Store the public endpoint and optional profile name in guild configuration. Keep secret material in deployment TOML. Preserve Attu's existing installation and authenticated behavior. Validate before login, redirects and writes. Isolate sessions and close retired clients on reload.

Use site information for names and links. Check summary, random and search requests preserve the installation path. Use `https://attuproject.org/` for Attu and anonymous `https://en.wikipedia.org/w/` for Playground. Verify the final `api.php` and `rest.php/v1` paths. Disable its block command, activity reactions and scheduled writes. Bind each persistent view to its original site, guild and invoker across restart. Expire ambiguous legacy or revoked views safely.

**Exit** Mock both sites in one process. Alternate lookups, images, random articles and pagination across reload and restart. Assert exact request destinations, no credential or cookie crossover and zero unauthorized mutations, including stale commands and scheduled work. Confirm authorized Attu flows still work. If the target site's search route differs, verify a compatible read adapter before enabling search.

## 4. Gregorian calendar, reminders and opening (not started)

Depends on 1 and 3 for rollover routing. Opening also requires 2. Compute each Gregorian span from consecutive local January 1 midnights in the chosen IANA zone. Store the true boundary even after a delay. Preserve Attu PC/TT formatting, manual controls and Haracalnde reminders. Hide Gregorian time controls and reject advance, pause, dilation and epoch edits through commands, admin patches and bridge operations.

Render AD throughout lookups, statistics, search, markers, links and voice channel names. Test `# <<< Year 2026 AD >>>` and `Current Year: 2026 AD` exactly. Build links from recorded years, avoiding the year-1 loop in `tasks/nova_year.py`. Reconcile partial rollover by guild, year and destination before retrying. Make announcements optional. Validate actual reminder dates and define the delivery time for partial dates.

**Exit** With controlled time, cover December 31, delayed startup, restart after the first marker, February 29 in 2000 and 2028, rejection in 2100, day 31 and a zone offset change. Verify one marker per selected channel, correct year record, link count, statistics, voice name, reminders and zero Playground wiki writes. Repeat Attu regressions alongside Playground.

## Decisions and rollout gates

- Retention decision, 2026-12-24. Playground keeps ordinary message records for 30 days and moderation logs for 90 days. Attu keeps both indefinitely. The operator cleared Playground channels. Let existing stored history age out through normal cleanup without a separate purge. Leave database backup rotation unchanged.
- Proposed enforcement for phase 1. Measure age from original creation or moderation event time. Edits and backfills cannot restart the clock. Bound backfills to the retained window and test both cutoffs, replays and guild isolation with controlled time. Review a dry-run inventory before enabling expiry. Confirm whether Discord log posts are included, which posts the bot may remove and when CCBoard copies expire. Do not remove ordinary Discord messages.
- Before opening, deliver one pasteable block of nova-admin commands. No dedicated import command required. Validate names and permissions, select and verify `jhns-playground`, set restrictions and destinations before enabling features, then read back the effective values. Rehearse a failed guild selection and a failed setting offline. Stop before subsequent writes on failure. Do not assume a multi-command batch is atomic.
- Choose excluded channels and threads, board audience, restricted log channel and storage notice before intake. Publish the notice before enabling collection.
- Before opening, choose the time zone, reminder defaults, initial recorded year, marker and announcement targets, voice channel, roles, voting rules and personality. Verify actual Wiki compatibility and the command transition with the operator. No live Discord interaction, Wiki write, publication or deployment without explicit authorization.
- For each change, follow [AGENTS.md](../../AGENTS.md) for unit, component, config roundtrip, permission, extension registration, migration rollback, documentation and full offline checks. Record implementation commits, landing and operator evidence separately. After authorization, compare both guild menus and outputs with the baseline in a restricted pilot. Stop on cross-guild effects. Disable Playground intake, jobs and commands, restore prior config and command registrations, and verify Attu plus emoji hosting before retrying.

## Pre-mortem

- **High, privacy.** Existing records can resurface after exclusion. Seed a private historical reply and attempt board regeneration and deletion logging in phase 1.
- **High, integration.** Global sync can remove Attu commands or expose privileged handlers. Inspect the desired registration diff before sync and exercise stale interactions without network access in phase 1.
- **High, isolation.** A restored view can select the wrong authenticated client. Change profiles between page clicks and replay a saved view after restart in phase 3.
- **Medium, recovery.** A crash after sending but before checkpointing can duplicate a marker. Inject that failure in phase 4 and reconcile the actual destination before resending.
