# jhn's Playground

Planned 2026-12-24. Based on the [Playground proposal](../../docs/features/playground.md). Reviewed against application `d6cdf9e` and Wiki `8eaf157`. Operator checks and rollout remain pending.

## Decision

Use the proposed shared bot account with guild-specific command definitions and shared handlers. A second deployment isolates clients but needs another identity and duplicates operations. A single global menu with callback checks is cheaper but exposes the wrong options and descriptions. Keep the account-wide avatar, rotation schedule and egg-count presence shared. Scope content, permissions, destinations and persistent state by guild. Treat each feature flag as a runtime gate for handlers, listeners, scheduled jobs and admin operations. Reconcile guild menus when settings change and retire overlapping global registrations.

Deliver four independently verifiable changes. Preserve Attu defaults and let Playground records age out under the agreed retention policy. Gate Playground collection and publication separately from emoji hosting. Require explicit opt-in after policy review, including for an already authorized Playground guild. The Rust delivery queue, moderation webhooks, bulk summaries and a one-off historical purge are outside this plan.

## Playground launch settings

The opening batch uses these settings from the repository checkout. Keep IDs as decimal strings. Validate ownership, bot permissions and role mentionability before applying. No channels have been queried.

| Purpose | ID or setting |
|---|---|
| Guild | `jhns-playground` |
| Welcome | `1584606805210697870` |
| New Year's announcement | enabled in `1584734042455281735` |
| Announcement ping role | `1238159287067480084` |
| Restricted moderation logs | `1585706794154467541` |
| CCBoard | `1584738216203002066` |
| Current year voice channel | `1208299890149695538` |
| Bot color role | `1585708396777046117` |
| Year links and manual markers | disabled |
| Calendar | Gregorian AD, `America/New_York` (EST/EDT), noon local reminder default |
| Egg gameplay | disabled at launch, keep emoji hosting and voting active |

Annual markers only in these seven channels, including welcome.

```text
1584606805210697870
901873740890132542
918980293623418921
572245558475882512
1253503899222933556
1492346788601135154
1584732988011450378
```

Exclude the following eight channels and their threads from message storage. No extra CCBoard exclusions. Shared privacy checks still apply to quotes, snapshots and board eligibility.

```text
572148465870700546
621695950217281550
1433477949704769536
1556487959039971328
1256800104082313257
1566546121927688324
1204251832218816522
1585706794154467541
```

### Voting and wording

CCBoard needs six positive points. Use `#f3c430`, no negative votes or negative threshold, empty account links and display names. Set `super_bonus` to 1 and `points_label` to `<:common_egg:1487504164119380170>`. A single eligible super ⭐ or super mythical egg qualifies. Test that a regular five-point vote falls short and that a qualifying post renders the common egg after the score.

| Points | Reaction keys |
|---|---|
| 5 | `⭐`, `<:mythical_egg:1487504167898452039>` |
| 4 | `<:legendary_egg:1487504166988284095>` |
| 3 | `<:rare_egg:1487504166124261449>` |
| 2 | `<:uncommon_egg:1487504165012766740>` |
| 1 | `<:common_egg:1487504164119380170>`, `🥚` |

Use a teacher-at-recess tone. Render only the intended user or role mention. Check the 2027 greeting and substitute the actual year thereafter.

- Welcome `Welcome to the Playground! {user}!`
- Streak `{user} is on a streak!`
- New Year `{role} The year is now {year} AD :fireworks:`

## 1. Guild boundaries and safe intake (closed in ae76f46)

No dependencies. Capture Attu's command tree, wording, feature settings and representative outputs in offline fixtures. Trace the existing Playground guild configuration before selecting defaults, including its emoji hosting role. Preserve legacy Attu behavior without granting new or unidentified guilds Attu privileges.

- Carry settings through `GuildConfigDocument`, `GuildConfig`, `NovaConfig.load_guild()`, admin validation, reload and cache invalidation. Reject foreign channel and role IDs. Prove a complete path with a guild-specific year lookup and a gated message listener. Retain synchronous `/ping` and ensure a sync failure cannot silently remove Attu commands.
- Define a shared channel policy before enabling other features. Apply it to live messages, edits, threads and parents, attachments, startup and manual backfills, referenced messages, cached history, CCBoard snapshots and moderation transcripts. Check both source visibility and destination audience. Fail closed when permissions or origin cannot be resolved. Recheck queued work after reload.
- During phase 1, probe later assumptions offline. Compare generated guild menus with the installed pycord version, test a Wiki transport fixture under `/w/`, and verify that disabling year links bypasses the current link builder. Record what each needs before widening the implementation.

### Guild permission audit

Add read-only `guild permissions [--json]` to nova-admin for any selected, authorized guild. Follow the existing admin ops and signed bridge path so the bot evaluates its own effective access using current guild state, even after `guild use <slug> --no-cache`. Never change permissions, post test messages or read message content.

- Map every enabled command, listener, scheduled task and maintenance operation to its actual permission needs. Extend this inventory as phases 2 through 4 add features. Support previewing the planned feature set and destinations before enabling them. Skip disabled features while checking independent duties such as emoji hosting.
- Walk all guild channels and available threads, including configured targets missing from the inventory. Evaluate effective bot permissions after role and member overrides, category inheritance, thread membership and restrictions. Check visibility, history, sending, embeds, attachments, reactions, emoji use, thread operations and message management only where required. Respect exclusions and flag a public moderation destination separately.
- Check guild-wide requirements such as audit log access, expression management, voice channel renaming, announcement role mentionability and whether the bot can edit the color role given hierarchy and managed status. Never suggest blanket Administrator access.
- Summarize passes, missing permissions, skipped checks and unknowns. Group findings by feature and target with the affected action, exact missing permission or constraint, and smallest corrective action. Include string IDs in JSON. Missing targets, incomplete inventory and unavailable bot state must never produce an all-clear.
- Verify offline through CLI, admin API and bridge tests. Cover an overwrite denying one of seven marker channels, an inaccessible thread, an uneditable role, disabled eggs with active emoji hosting, a foreign guild ID and a clean rerun after correction. Assert no mutations and matching text and JSON results.

**Exit** Demonstrate a failed permission preview blocks activation and a corrected preview passes. In two guilds with overlapping users, save, reload and restart with opposite settings. Show the expected command trees, no duplicate globals and rejection of stale callbacks. Feed a unique excluded message through every path above, including a quoted reply from an allowed channel. Assert no new stored copy, attachment fetch, transcript or public output. Existing rows remain unchanged. Confirm a permitted Attu message still works.

## 2. Community features and appearance (closed in cd58e04)

Depends on 1. Reuse CCBoard and moderation handlers. Hide Playground egg commands and gate callbacks, listeners and jobs. Defer gameplay and cross-server egg migration to the backlog. Disable Playground legacy Starboard. Configure board channel, weights, threshold, bonus, points label, linked accounts and display names independently. Preserve bot-authored post IDs on edits. Restrict moderation logs and admin-only debug and maintenance actions.

- Move welcome, responses, reactions and streak wording into validated message keys. Resolve guild override, selected profile (`attu.toml` or `playground.toml`), then `default.toml`. Package `config/personalities/` in the runtime image despite the current Docker exclusion. Preserve Attu custom emoji, “weap” and “sweaps”. Keep permissions, eras and scoring separate. Support profile listing, preview, comparison, override and single-key reset through nova-admin.
- Configure one explicit `emoji_guild_id` for the five egg and six progress emojis in startup and manual sync. Compute one avatar color and apply each guild's own role. Gate icon and logo emoji updates separately. Leave Playground's icon and logo emoji untouched.

**Exit** Test the packaged profiles, invalid placeholders and live reset without restart. With the same member in both guilds, verify separate board votes and leaderboards. Prove Playground cannot collect, hatch, gift or open egg threads while Attu retains its existing game. Test all seven voting reactions independently of the game. Show one avatar rotation, two correct role targets, only Attu icon and logo updates and one stable emoji host with features toggled. Prove restricted logs cannot feed a public board.

## 3. Wiki isolation and persistent searches (closed in 5ba30a5)

Depends on 1. Can proceed independently of 2. Replace the singleton in `nova_core/wiki/__init__.py` with scoped clients. Bind private TOML credential profiles to authorized guilds and exact installation URLs. Store the public endpoint and optional profile name in guild configuration. Keep secret material in deployment TOML. Preserve Attu's existing installation and authenticated behavior. Validate before login, redirects and writes. Isolate sessions and close retired clients on reload.

Use site information for names and links. Check summary, random and search requests preserve the installation path. Use `https://attuproject.org/` for Attu and anonymous `https://en.wikipedia.org/w/` for Playground. Verify the final `api.php` and `rest.php/v1` paths. Disable its block command, activity reactions and scheduled writes. Bind each persistent view to its original site, guild and invoker across restart. Expire ambiguous legacy or revoked views safely.

**Exit** Mock both sites in one process. Alternate lookups, images, random articles and pagination across reload and restart. Assert exact request destinations, no credential or cookie crossover and zero unauthorized mutations, including stale commands and scheduled work. Confirm authorized Attu flows still work. If the target site's search route differs, verify a compatible read adapter before enabling search.

## 4. Gregorian calendar, reminders and opening (offline work complete in 98d0e72, opening pending)

Depends on 1 and 3 for rollover routing. Opening also requires 2. Compute each Gregorian span from consecutive local January 1 midnights in the chosen IANA zone. Store the true boundary even after a delay. Preserve Attu PC/TT formatting, manual controls and Haracalnde reminders. Hide Gregorian time controls and reject advance, pause, dilation and epoch edits through commands, admin patches and bridge operations.

Render AD throughout lookups, statistics, search, markers and voice channel names. Test `# <<< Year 2026 AD >>>` and `Current Year: 2026 AD` exactly. Skip Playground year-link jobs, including forced rebuilds. Preserve Attu links. Reconcile partial rollover by guild, year and destination before retrying. Send the annual greeting once with the configured role. Validate actual reminder dates and use local noon by default.

**Exit** With controlled time, cover December 31, delayed startup, restart after the first marker, February 29 in 2000 and 2028, rejection in 2100, day 31 and noon on both sides of Eastern daylight saving transitions. Verify seven automatic markers, no manual markers or year-link posts, correct year record, announcement, statistics, voice name, reminders and zero Playground wiki writes. Repeat Attu regressions alongside Playground.

### Operator batch

After deploying matching bot and admin versions, check the live menu, wiki pilot and [storage notice](../../docs/features/playground.md#opening-batch). In the matching nova-admin checkout enter this once.

```text
playground open
```

Review names, permissions, the private log audience, board visibility and exclusions before entering the guild ID. Review expiry counts before confirming `30/90`. Each write persists immediately. Inspect saved state before retrying. Verify the final report, initial recorded year, live permissions and menu in both guilds. No live steps have been run here.

## Decisions and rollout gates

- Retention decision, 2026-12-24. Playground keeps ordinary message records for 30 days and moderation logs for 90 days. Attu keeps both indefinitely. The operator cleared Playground channels. Let existing stored history age out through normal cleanup without a separate purge. Leave database backup rotation unchanged.
- Phase 1 enforcement. Measure age from original creation or moderation event time. Edits and backfills cannot restart the clock. Bound backfills to the retained window and test both cutoffs, replays and guild isolation with controlled time. Review a dry-run inventory before enabling expiry. Ordinary expiry removes database records only. Keep featured source records and CCBoard snapshots indefinitely unless explicitly purged or the original is deleted. Test both events and prevent backfill from restoring purged snapshots. No age-based deletion of Discord originals or board posts.
- The only Discord retention action is deleting DoomBot's own moderation log posts in Playground's configured log channel after 90 days. Track log post IDs independently of ordinary message storage, which excludes the log channel. Verify guild, channel, bot author and log provenance before deletion. Skip uncertain matches. Test that member messages, other bots, unrelated DoomBot posts, Attu logs and younger logs survive. Expire stored moderation records at 90 days as well.
- Before opening, deliver one pasteable block of nova-admin commands. No dedicated import command required. Select and verify `jhns-playground`, validate names and run the permission preview against the intended settings. Stop on missing or unverifiable required access. Set restrictions and destinations before enabling features, then read back the effective values and rerun `guild permissions` against the loaded configuration. Rehearse a failed guild selection and a failed setting offline. Stop before subsequent writes on failure. Do not assume a multi-command batch is atomic.
- Verify the exclusions, board audience and restricted log channel before intake. Publish the notice before enabling collection.
- Before opening, verify the settings above and confirm the initial recorded year. Verify actual Wiki compatibility and the command transition with the operator. No live Discord interaction, Wiki write, publication or deployment without explicit authorization.
- For each change, follow [AGENTS.md](../../AGENTS.md) for unit, component, config roundtrip, permission, extension registration, migration rollback, documentation and full offline checks. Record implementation commits, landing and operator evidence separately. After authorization, compare both guild menus and outputs with the baseline in a restricted pilot. Stop on cross-guild effects. Disable Playground intake, jobs and commands, restore prior config and command registrations, and verify Attu plus emoji hosting before retrying.

## Pre-mortem

- **High, privacy.** Existing records can resurface after exclusion. Seed a private historical reply and attempt board regeneration and deletion logging in phase 1.
- **High, integration.** Global sync can remove Attu commands or expose privileged handlers. Inspect the desired registration diff before sync and exercise stale interactions without network access in phase 1.
- **High, isolation.** A restored view can select the wrong authenticated client. Change profiles between page clicks and replay a saved view after restart in phase 3.
- **Medium, recovery.** A crash after sending but before checkpointing can duplicate a marker. Inject that failure in phase 4 and reconcile the actual destination before resending.
