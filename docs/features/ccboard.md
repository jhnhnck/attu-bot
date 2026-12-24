# ccboard

reference for the ccboard feature — the replacement for the legacy starboard. behavior rules, embed structure, configuration, and code pointers.

the `starboard.enabled` and `ccboard.enabled` switches are independent. keep one writer active per guild and pause both during [conversion](#starboard-cutover).

---

## architecture

```
apps/bot/nova_core/ccboard/
  __init__.py        # shared per-message lock dict + _pending_bot_removals echo-suppression set
  watcher.py         # raw reaction event handlers; backfill, redirect, one-vote enforcement
  manager.py         # ManagerTask(BaseTask); 10s poll, 60s settle debounce
  builder.py         # rule-pipeline embed builder; pure (entry, config, state) → state
  migration.py       # one-shot starboard → ccboard data migration
  auditor.py         # AuditorTask(BaseTask); manual-only; reconcile_entry + recount_entry (phases 2.2 / 2.3) + discover/orphan stubs
```

three collections hold board data and maintenance progress.

- **`ccboard_reactions`** — `ReactionDocument`, one per `(message_id, user_id)`. soft-deleted on remove, refreshed in place on same-emoji re-react, replaced on different-emoji vote change. `last_recounted_at` is stamped (None / unix timestamp) every time `point_value` is re-snapshotted (watcher refresh, auditor recount); the auditor's staleness predicate uses `(last_recounted_at or reacted_at) < cfg.weights_updated_at` to find records whose snapshot predates the most recent weight change.
- **`ccboard_entries`** — `BoardEntryDocument`, one per tracked message. holds the static `MessageDocument` snapshot taken at first track, the `effective_author_id` (resolved credit author), `is_dirty` pickup flag, and the leaderboard-relevant aggregates (`net_points`, `positive_points`).
- **`ccboard_maintenance`** stores the latest job per guild. a revision check protects checkpoint ownership. conversion temporarily stores the pending message and reply for a consistent retry. linked regeneration saves the original and post ID pairs selected at the start.

the repositories live in `apps/bot/nova_core/ccboard/repositories.py`. maintenance uses the same database as the entry repository.

---

## configuration

per-guild in mongodb under `ccboard`:

| field | type | purpose |
|---|---|---|
| `enabled` | `bool` | enables the watcher and manager and routes /stars to CCBoard. defaults to false |
| `channel_id` | `int` | id of the ccboard channel |
| `emojis` | `dict[str, int]` | emoji → signed integer point value (e.g. `{'⭐': 1, '💀': -1}`) |
| `super_bonus` | `int` | extra magnitude for a super reaction (default 1). positive weights gain one, negative weights lose one and zero stays zero |
| `display_names` | JSON object | Discord user ID strings mapped to display names for this guild. defaults to `{}` |
| `account_links` | JSON object | alternate or previous account ID strings mapped directly to current primary account ID strings. defaults to `{}` |
| `standalone_bot_posts` | list of strings | reviewed bot original IDs that should never credit a reply target during conversion or first tracking. defaults to `[]` |
| `migration_overrides` | JSON object | conversion-only corrections keyed by legacy message ID strings. defaults to `{}` |
| `migration_exclusions` | JSON object | original ID strings mapped to historical post ID strings or `null` for unlinked originals. defaults to `{}` |
| `threshold` | `int` | minimum positive points to create a board post (default 2) |
| `negative_threshold` | `int or null` | signed cutoff for negative votes alone. must be below zero. omitted or null disables this route to posting |
| `points_label` | `str` | display name for points in the post content string (default `'stars'`) |
| `positive_color` | `str` | embed hex color when `net_points > 0` (default `'#EEDD20'`) |
| `negative_color` | `str` | embed hex color when `net_points <= 0` (default `'#DD2020'`) |
| `weights_updated_at` | `int` | unix timestamp; set by the web save handler when `emojis` or `super_bonus` changes. drives the auditor's recount staleness predicate (phase 2.3) |

only emojis listed in `emojis` are tracked. any other reaction is silently ignored.

the admin API saves guild settings and requests a bot reload. verify both switches after each change.

---

## display names for deleted users

set a name by the exact Discord user ID. use a single line of 1 to 80 characters with at least one non-whitespace character. the bot uses the configured name wherever that ID appears, even if the account is still active. it never guesses identities from names.

```text
config set ccboard.display_names.111111111111111111 "Former Member"
config get ccboard.display_names
```

a single-ID edit preserves the other names. to remove a name, read the map and replace it without that ID. `config set ccboard.display_names {}` clears all names for this guild.

- post and reply headers use the original posting account. unmapped accounts retain the name saved in the message snapshot
- leaderboards and new streak announcements use the primary account after account linking. unmapped accounts retain their mentions
- display names leave snapshots, votes, credit and account links unchanged. wait for any active maintenance job to finish before changing settings. use `ccboard regen --linked-only` to refresh existing board posts after a change

## linked accounts

each guild can link alternate or previous accounts to a primary account. use verified Discord IDs. matching names never establish identity. the setting affects CCBoard only. it grants no permissions and does not change the account shown on a message or reply.

read the current map first. the following example links two accounts to one primary. replace the sample IDs and preserve any unrelated pairs when saving the full map.

```text
guild use <slug>
config get ccboard.account_links
config set ccboard.account_links {"111111111111111111":"333333333333333333","222222222222222222":"333333333333333333"}
config get ccboard.account_links
```

use quoted decimal IDs. self-links, chains and cycles are rejected. when changing a primary, point every other account directly to the new one. omit a pair to unlink it. `{}` clears all links. avoid changing the map during a conversion or linked regeneration because resume verifies the original settings.

- credit, received points, messages starred, positive votes given and sweep streaks use the primary account. a bot reply still shows the bot and uses the triggering person's primary for credit
- self-votes from any linked account are ineligible. a live self-reaction is removed from the account that made it
- each account keeps its normal one-reaction rule. across accounts, count the vote with the largest absolute weight after the super bonus. the primary wins ties. if only alternates tie, the lowest numeric ID wins. a −3 beats a +2 and contributes only to the negative cutoff
- stored reactions keep the actual account ID. removing the winning reaction lets the next strongest active vote count. unlinking cannot recover votes skipped at conversion or removed from Discord

the bot reloads guild settings after a save. new reactions use the current map. on startup and after a change, the enabled manager recalculates existing scores from stored active votes. changed linked posts are queued for sync. this refresh alone does not publish unlinked entries. `linked_score` marks scores calculated with links so they can be revisited even after the last link is removed and the bot restarts.

## behavior rules

- any user can react to any message with a configured emoji
- self-reactions don't count and are auto-removed; the self check uses `effective_author_id` so bot-attributed messages still credit the original user
- reactions **by** bot users are ignored; bot-**authored** messages remain eligible
- each user gets **one vote per message** across all configured emojis
- reactions on the board post itself redirect to the original message; reactions on `/stars` display messages also redirect (multi-key index on `display_message_ids`)
- sum positive and negative votes separately. create a post if the positive sum reaches `threshold` or the signed negative sum falls to or below the configured `negative_threshold`
- add the two signed sums for the displayed and credited score. with cutoffs +6 and -6, +2 and -6 qualify and credit -4. +6 and -6 qualify once and credit zero. +5 and -5 do not qualify
- the threshold applies to new posts and replacements. existing posts keep their IDs and update in place even at zero points. an uneditable post below threshold gets no replacement reply
- clearing all reactions soft-deletes the votes and updates the score. use an explicit purge to remove a tracked post
- if a post was deleted externally, the next sync clears the stale reference and recreates the post only if it qualifies
- a reaction record is only soft-deleted on an explicit `reaction_remove` event — never assumed removed
- bot-removal echo suppression: every time the watcher calls `discord.remove_reaction` itself, it registers a `(channel_id, message_id, user_id, emoji_str)` key on `_pending_bot_removals` before the api call. the echoed `on_raw_reaction_remove` consumes the key and returns early. without this, vote changes and self-star auto-removals would corrupt point totals.

---

## attribution: `effective_author_id`

human posts credit their author. bot replies with an available target credit its author through `effective_author_id`, unless the original ID is listed in `standalone_bot_posts`.

main and quoted reply headers link author names to their messages without profile pictures. a bot reply keeps the bot’s name in the main header. credit goes to the person whose message triggered the reply. conversion removes that person’s own vote after combining duplicate reactions and before computing scores and threshold eligibility. the entry and its existing post stay linked, even at zero points. the converter leaves legacy votes and Discord reactions untouched.

standalone bot posts keep their votes, points, author, board link and eligibility for top messages. they award no personal credit, are absent from user leaderboards and author-filtered browsing, and break sweep streaks. votes given still count for the voters.

if a bot reply target is unavailable, the post also remains uncredited. reviewed standalone IDs skip reply lookup even if a target becomes available later. changes to this list do not rewrite existing CCBoard entries.

---

## post format

board posts and `/stars` displays bold the score and label together, leaving the jump link outside the formatting, as in `**5 points** | {jump_url}`

positive scores use `positive_color`. zero and negative scores use `negative_color`. to keep the legacy star yellow, copy the star hex value from `config list starboard` into `ccboard.positive_color` before regenerating linked posts. this color applies to all positive scores, regardless of the dominant emoji.

forwards show the forwarding author and a `forwarded message` footer. the embedded text and media come from the forwarded snapshot when available. new records leave `refs.reply_to` empty for forwards. conversion and live tracking ignore historical reply IDs on forwarded messages, so they never look up or credit the source as a reply target. the builder also suppresses any stale reply quote during regeneration.

when someone replies to a board post or a `/stars` display, quote the original author's name, message and jump link. conversion uses the stored display reference or the legacy board mapping. for older displays without a reference, it checks the bot identity, score format and jump link against the same guild's legacy entry. live tracking also checks CCBoard post and display IDs. resolve one level only. if no matching original is available, keep the direct reply context. the quote does not change credit, votes, the direct reply ID or the permanent board link.

embed content is built by the rule pipeline from a static `snapshot: MessageDocument` (and optional `reply_snapshot`). edits to the original message are intentionally not reflected — the snapshot is taken at first tracking and never updated.

rules applied in order:

1. `rule_base` — author, timestamp, jump url, color
2. `rule_reply_context` — prepend reply-context embed when `reply_snapshot` is set
3. `rule_text_content` — `description` from `snapshot.content.text`
4. `rule_primary_image` — first image attachment → `image.url` and `embed.url = jump_url`
5. `rule_extra_images` — remaining images → extra embeds, each with `url = jump_url` so discord renders a connected gallery (multi-image fix vs. legacy starboard)
6. `rule_link_previews` merges simple previews into the main embed and adds rich previews separately. it skips previews with no visible content, including URL-only metadata, while preserving the original message text and images
7. `rule_sticker` — sticker-only messages → sticker url as image, description = `*sticker*`
8. `rule_voice_memo` — voice memo → no-preview notice
9. `rule_gif` — gif/gifv links → real gif url, not the png proxy
10. `rule_forwarded` sets the main embed footer to `forwarded message`

helpers (`parse_jump_url`, `_is_image`, `_looks_like_image_url`, `_hydrate_stored_embed`, `_should_merge_stored_embed`, `_parse_color`) are reused from the legacy starboard via direct import — not duplicated.

---

## key functions

| function | module | purpose |
|---|---|---|
| `handle_reaction_add(...)` | `watcher` | `on_raw_reaction_add` entry point; backfill + one-vote enforcement |
| `handle_reaction_remove(...)` | `watcher` | `on_raw_reaction_remove`; consumes `_pending_bot_removals` key first |
| `handle_reaction_clear(...)` | `watcher` | bulk soft-delete on full clear |
| `handle_reaction_clear_emoji(...)` | `watcher` | bulk soft-delete by emoji |
| `ManagerTask.run()` | `manager` | 10s poll; finds dirty entries past the 60s settle debounce |
| `_sync_post(entry, config)` | `manager` | create or update the board post for one entry |
| `build_embeds(entry, config)` | `builder` | runs the rule pipeline and returns the full embed list |
| `ccboard convert [--confirm]` | preview a guild copy or explicitly import into empty CCBoard collections for this guild |
| `AuditorTask` (+ `reconcile_entry`, `reconcile_guild`, `recount_entry`, `discover_guild`, `cleanup_orphans`) | `auditor` | manual-trigger task; `reconcile_entry` (phase 2.2) carries a `to_recount` bucket gated by the staleness predicate `(last_recounted_at or reacted_at) < cfg.weights_updated_at` (phase 2.3, option B+); `recount_entry` is a thin tag wrapper; `reconcile_guild` (phase 2.4) iterates all entries per-guild under a 90s budget; `discover_guild` (phase 2.4) scans channel history scoped to channels with existing entries under the same budget; `cleanup_orphans` (phase 2.5) scans the ccboard output channel for bot-authored posts with no `BoardEntryDocument` twin; respects a grace period so recently-failed manager writes are not prematurely deleted |

---

## sweeps

after a *new* board post is created (not an update), the manager counts the leading run of consecutive posts by the same credited author at the tail of the guild's board history (ordered by `last_synced_at` descending). a different author or an uncredited post breaks the streak.

| streak | announcement |
|---|---|
| 3 | `**<@user> sweaps!**` |
| 5 | `**<@user> sweaps more!**` |
| 11 | `**<@user> sweaps even more!**` |

only announces at exactly those counts. sent as an embed in the ccboard channel with bot theme color and no title or footer. errors during sweep checks are swallowed so they never block post creation.

---

## commands

the command extensions register `/cc` and `/stars` once before connection. the board manifests then wire listeners, tasks and repositories without registering commands again.

the /stars commands use CCBoard when enabled. otherwise they use the legacy reader. /stars recheck pauses when both switches are off.


repair and inspection ops are admin api routes under `/admin/ops/{slug}/ccboard/*`, listed here in their `scripts/nova_admin.py` REPL form (the `/fix` and `/debug` slash groups no longer exist)

| command | purpose |
|---|---|
| `/stars random` | returns a random `ccboard_entries` entry (ccboard) or a legacy starboard message; ccboard response id appended to `display_message_ids` (cap 20) |
| `/stars lost` | returns entries with no current board post (ccboard) or legacy lost messages |
| `/stars recheck <link>` | calls `reconcile_entry(confirm=True)` on the entry when ccboard is active; mirrors legacy recheck behavior |
| `/stars leaderboard most-stars` | top users by net points received (ccboard-backed) |
| `/stars leaderboard most-starred` | top users by number of board entries (ccboard-backed) |
| `/stars leaderboard most-given` | top users by count of active positive votes given (ccboard-backed) |
| `/cc stars top-messages` | top entries by net points (ccboard-backed); shows "coming soon" on non-enabled guilds |
| `ccboard convert [--confirm [--resume]]` | preview the copy or schedule a confirmed copy. preserves links and never edits board posts |
| `ccboard regen --linked-only [--resume]` | schedule edits to existing posts only. this command writes to Discord |
| `ccboard status` | show the last maintenance operation, state, processed count, total and outcome counters for the selected guild |
| `ccboard regen` | mark every entry dirty for normal manager processing. can publish unlinked messages or replace missing posts. avoid during cutover |
| `ccboard purge <id>` | accepts the original message, the board post, or a `/stars` display message; soft-deletes every reaction record, deletes the board post if linked, removes the entry |
| `ccboard recover [--confirm]` | preview recent untracked messages in channels with entries. confirmation creates missing entries |
| `ccboard recount [<id>] [--confirm]` | auditor reconcile + recount pass. with an id runs `reconcile_entry` on that entry: diffs `ccboard_reactions` against live discord state and additionally re-snapshots `point_value` for any active record stale per `(last_recounted_at or reacted_at) < cfg.weights_updated_at`. default dry-run; `--confirm` writes adds/replaces/recounts, soft-deletes phantom votes, strips self/bot/extra reactions via `_safe_remove_reaction`. degrades to add+replace-only when discord pagination is partial. summary fields: `add` / `replace` / `remove` / `recount` / `match` / `strip_invalid` / `strip_extras`. without a link calls `reconcile_guild`: iterates every entry in the guild with a 90s budget; guild-wide recount inherited free via the staleness predicate |
| `ccboard cleanup [--confirm]` | orphan-post cleanup pass: calls `auditor_task.cleanup_orphans`; scans the ccboard output channel (`cfg.channel_id`) for bot-authored messages that have no corresponding `BoardEntryDocument.starboard_message_id`; only considers posts older than the grace period (default 7 days). default dry-run; `--confirm` deletes the orphan posts. 90s budget |
| `ccboard reactions <id>` | lists every `ReactionDocument` (active and removed) for one entry with point value, super flag, source location, `reacted_at`, and `last_recounted_at` (when set) |

---

## starboard cutover

migrate one guild at a time. `scripts/nova_admin.py` sends `POST /api/admin/ops/{slug}/ccboard/convert` to the admin server. the server resolves the slug and calls the signed `/bridge/ops/ccboard/convert` endpoint. an empty JSON object previews. only a JSON boolean `dry_run=false` requests writes. the conversion never changes feature switches.

### rehearse and back up

1. rehearse against an isolated restored copy with a controlled Discord target. check counts, elapsed time, an interrupted import and the watcher versus recount on the same message. verify one active vote per user and correct totals
2. before any production settings or data changes, take a fresh backup of the database including guild settings, messages, starboard and all three CCBoard collections. record the snapshot identifier and timestamp. verify a restore in isolation and compare counts
3. select the intended guild with `guild use <slug>`. check `guild status`, `feature list`, `config list starboard` and `config list ccboard`. stop if CCBoard is already active or contains data for this guild
   If a settings request fails, read the stored section again before retrying. A database write can succeed before cache invalidation or bot reload fails. After restoring bridge connectivity, run `reload guild` for the selected guild and verify the settings before preview.

4. keep CCBoard off. set `ccboard.channel_id` to the existing board channel and give every legacy emoji a weight. replace the example custom emoji IDs with the guild's IDs

```text
config set ccboard.emojis {"⭐":5,"<:ccup:111111111111111111>":2,"<:ccdown:222222222222222222>":-2}
config set ccboard.super_bonus 1
config set ccboard.threshold 6
config set ccboard.negative_threshold -6
config set ccboard.points_label "points"
config list ccboard
```

legacy checks each emoji separately and weights a super reaction at 1.5. with these CCBoard settings, a super star scores +6, a super ccup +3 and a super ccdown -3. one super star or two super ccdowns from distinct voters qualify. review the preview before switching.

### review historical exceptions

compare each flagged original with its board post. record the decision and reason privately. for a duplicate, verify the record to keep separately. leave its ID out of the exclusion map. keep all snowflakes as decimal strings.

after backing up and selecting the guild, read `config get ccboard.migration_exclusions`. merge approved exclusions with existing ones before replacing the whole map. for example, `config set ccboard.migration_exclusions {"111111111111111111":"222222222222222222","333333333333333333":null}` preserves the first historical post and skips a second original that has no board post. verify the saved value after reload.

bot posts without a reply target receive no credit automatically. reserve the list for reviewed exceptions where a stored reference could otherwise grant credit if the target becomes available. for these posts, set `ccboard.standalone_bot_posts` before conversion. use original message IDs, for example `config set ccboard.standalone_bot_posts ["333333333333333333"]`. merge with existing IDs first. keep these posts out of the exclusion map. compare `reviewed_standalone_posts` with the number of reviewed IDs and investigate any difference before applying.

preview and confirmation check the reviewed pairs against the current guild before copying. missing originals, changed links or a protected post shared with an included entry block conversion. investigate the mismatch and repeat preview. excluded entries contribute no votes or scores and remain untouched in legacy storage. keep the map after cutover so discovery, reaction tracking and orphan cleanup continue to respect the exclusions. changing this setting does not undo an earlier import.

### correct individual migration records

the private review file records decisions and notes. only settings saved for the selected guild affect conversion. after backup, inspect `config get ccboard.migration_overrides`. preserve existing corrections when replacing the map. this example merges a display into an original and corrects two voters on that original. use actual IDs and configured emoji.

```text
config set ccboard.migration_overrides {"111":{"expected_post_id":null,"merge_into":"222"},"222":{"expected_post_id":"333","votes":{"444":{"emoji":"⭐","is_super":true},"555":null}}}
config get ccboard.migration_overrides
ccboard convert
```

each key is the original ID in the legacy collection. use decimal strings for every ID. each correction must include `expected_post_id`, the current board post ID or JSON `null` if unlinked. a mismatch or excluded source blocks conversion. omit a field to preserve it.

| correction | effect |
|---|---|
| `original_id` | redirect the entry to a different stored message in the guild. its author and channel replace the legacy values. use a merge if that message already has a legacy entry |
| `merge_into` | combine an unlinked duplicate with a retained original. specify only this field and `expected_post_id` on the duplicate. apply other changes on the retained entry. no chains or cycles |
| `reply_to` | replace the reply with a stored same-guild target, or clear it with `null`. credit and self-vote filtering follow the corrected reply. the original must be stored too |
| `post_id` | associate an unused stored bot post in the configured board channel that links to the corrected original. `null` detaches the post without editing or deleting it |
| `votes` | map voter IDs to `{"emoji":"⭐"}`, optionally with `"is_super":true`, to add or replace a vote. use `null` to remove an existing vote. configured weights determine points |

a changed post blocks preview and confirmation. the report lists the original, expected post ID and current link for each mismatch. check the current board post and votes before changing a correction. a duplicate with a live post cannot be merged by simply updating its expected ID.

the converter applies exclusions first. when merging, matching votes by the same account count once. if two records disagree on emoji or super status, specify that voter's decision on the retained entry. normal self-vote and linked account rules apply afterward. the preview and confirmed copy use the same corrections. resume checks the settings and source records including the merged duplicates.

these changes affect only the imported copy. they leave legacy records and Discord untouched. changing the setting after conversion does not rewrite CCBoard. a future live recount can replace manual vote corrections with the reactions it finds.

### preview and copy

1. run `ccboard convert`. the converter reads stored data only. verify the source count, post links and expected vote count. resolve any unweighted emoji, including retired ones
2. use `feature off starboard` and verify both switches are off. record the start of the gap and wait for in-flight backfills and reactions to finish. keep a single bot process and avoid concurrent repairs or config edits. repeat the preview against the paused source
3. run `ccboard convert --confirm` once. the bot may fetch missing originals and reply targets from Discord. it preserves linked post IDs and writes clean entries without publishing or regenerating posts
4. use `ccboard status` until conversion is complete. save the report before starting a new job. compare it with the paused preview and verify stored entry counts, active votes, points and sampled post IDs against the legacy records. keep both boards paused if any discrepancies remain

| report field | interpretation |
|---|---|
| `entries_processed`, `linked_posts` | included source messages and their existing post references |
| `excluded_entries` | reviewed originals omitted before scoring. add this and `merged_entries` to `entries_processed` to compare with the legacy source count |
| `overridden_entries`, `merged_entries` | source records with explicit corrections and the subset merged into other originals |
| `merge_overlap_votes` | repeated voter accounts across merged records |
| `added_votes`, `replaced_votes`, `removed_votes` | explicit vote edits before self-vote filtering and linked account scoring |
| `reactions_migrated`, `collapsed_votes` | distinct votes and extra records merged for the same user and message. the last stored vote wins, with super votes processed last |
| `skipped_self_votes` | votes from the credited author or their linked accounts skipped before import |
| `linked_votes_suppressed` | additional linked account reactions retained in `reactions_migrated` but omitted from scores |
| `reviewed_standalone_posts` | bot posts that matched the reviewed list and bypassed reply attribution |
| `unresolved_bot_replies` | bot replies with a missing target. preview uses stored messages only. if confirmation retrieves a target from Discord, credit and vote counts can change |
| `skipped_unweighted_emojis` | individual reactions missing weights. confirmation blocks before writing |
| `linked_below_threshold`, `unlinked_above_threshold` | retained posts meeting neither cutoff and unlinked entries meeting either cutoff on a future sync |
| `qualified_by_negative_score` | entries qualifying only through negative votes. entries meeting both cutoffs are excluded from this count |
| `missing_snapshots`, `discord_fetched`, `placeholder` | missing stored originals, successful fallback reads and unavailable originals retained with minimal snapshots. the last two counts are only known on apply |

an image-only original can be absent from the backup. preview reports a missing snapshot and makes no Discord requests. confirmed conversion tries to read the original. a successful fetch preserves attachment URLs, image metadata and embedded previews without downloading files. if the message is inaccessible, the converted entry has a placeholder. check the stored snapshot before publishing. conversion and linked-only regeneration leave unlinked entries unpublished.

if a linked entry has a missing original or a legacy total without voter IDs, compare the board post’s jump link with the original channel and message IDs before rechecking or recounting. stop on a mismatch and check both IDs for existing entries. preserve the post ID when correcting the mapping. a numeric total alone cannot identify voters. conversion fetches missing message content but does not rebuild votes from live reactions.

### enable and observe

run `feature on ccboard`, then check `feature list`. keep starboard off. verify a known post link, /stars browsing, leaderboards and a controlled reaction add and remove. check for duplicate posts. keep legacy data intact during observation.

run `ccboard recover` to preview discovery and `ccboard recount <message-id>` to inspect tracked originals affected during the gap. review before appending `--confirm`. discovery can create entries and recount can remove votes and Discord reactions. check redirected votes on board posts separately because recount reads the original. avoid mass regeneration and cleanup during cutover.

### refresh existing posts

after verifying the copy and reviewing any placeholders, get approval for Discord edits. keep Starboard disabled. run `ccboard regen --linked-only` and check `ccboard status`. this pass reads the latest stored score and snapshots under the message lock and edits the content and embeds in place, including posts below threshold. it never creates a post, replies, clears a link or marks an entry dirty. changed links, exclusions, missing posts and forbidden edits have separate counters and logs. other errors interrupt the pass. normal live processing continues independently if CCBoard is enabled.

confirmed conversion and linked regeneration run as background jobs. closing the admin shell does not pause them. conversion waits 50 ms per message. linked regeneration edits sequentially per guild as soon as the previous checkpoint is saved. all guilds share a rolling budget of ten linked attempts per second to leave room for interactive traffic. pycord applies Discord bucket resets and global retry delays. long edits renew the two-minute lease every 40 seconds without advancing the cursor. interruption retries the unconfirmed post on resume. check progress with `ccboard status` or the bot logs every 25 messages. preview remains synchronous and leaves checkpoints untouched.

the admin endpoints are `POST /api/admin/ops/{slug}/ccboard/regen-linked` and `POST /api/admin/ops/{slug}/ccboard/status`. send `{}` to start linked edits or read status at the respective endpoint. both write operations accept a boolean `resume`. conversion also requires `dry_run=false` to resume.

### interruption and restore

check `ccboard status` after a timeout or restart. a running checkpoint without an update for two minutes is reported as interrupted. verify the previous worker has stopped and inspect the logs before continuing. keep both boards paused for conversion. the commands below resume the corresponding interrupted job only.

- `ccboard convert --confirm --resume` verifies board settings, source records and imported votes, scores and links. a new conversion still requires an empty destination. a partial message is replayed with the saved snapshots and the same voter keys
- `ccboard regen --linked-only --resume` requires the same board settings and continues through the saved list. an interruption between a successful edit and checkpoint can repeat that edit in place

investigate any mismatch before proceeding. do not delete the checkpoint to bypass a refusal. a new job replaces the previous completed report for that guild.

if a restore is necessary, stop writers and obtain explicit authorization for the restore. account for other guilds and unrelated writes since the snapshot. verify the restored settings before restarting. a pre-cutover snapshot can restore legacy mode. repeat the conversion from that baseline before using CCBoard recovery.

there is no reverse synchronization. a database restore cannot undo Discord edits or guarantee recovery of every vote. discovery covers only the last 30 days in channels already represented in CCBoard. discovery and guild recount each have a 90-second budget. check skipped entries, missing sources and inaccessible channels manually. repeated passes can revisit the same prefix. record unresolved gaps before retiring legacy data.

---

## correctness invariants

these are load-bearing design constraints in the auditor and watcher. violating any one of them produces silent data corruption or double-counting.

- **per-message lock must wrap every watcher and auditor write**: `ccboard.get_lock(message_id)` returns an `asyncio.Lock` keyed to the message. both the watcher handlers (`handle_reaction_add`, `handle_reaction_remove`, etc.) and `reconcile_entry` acquire this lock before touching `ReactionDocument` or `BoardEntryDocument`. the lock is the only serialization against concurrent ops on the same message. never call repository methods outside the lock for a ccboard write.
- **echo suppression: register before the discord call**: before every `discord.remove_reaction` in `_safe_remove_reaction`, the `(guild_id, channel_id, message_id, emoji, user_id)` key must be registered on `_pending_bot_removals` *before* the API call is issued. `handle_reaction_remove` consumes and discards the key when it fires. if the key is missing, the echoed removal event decrements a point total that was already removed, corrupting `net_points`. the `before-call` ordering is the invariant — never invert it.
- **staleness predicate for recount eligibility**: `reconcile_entry` only re-snapshots a `ReactionDocument.point_value` when `(last_recounted_at or reacted_at) < cfg.weights_updated_at`. a record that was already recounted after the most recent weight change is left untouched. this is "option B+" — the design decision made in phase 2.1 (see log.md if needed). changing it to a blanket recount would clobber `last_recounted_at` tracking.
- **partial-pagination → suppress all removes globally on that entry**: when `_collect_live_reactions` encounters any pagination failure (`reaction.users()` raises or mid-stream loss), it returns `partial=True`. `_compute_diff` then suppresses every remove bucket (strip_invalid, strip_extras) across the whole entry — not just the failing emoji. this is deliberately conservative: a partial snapshot must never be treated as authoritative enough to justify soft-deleting reactions. the per-emoji granularity (bug #16) is a future refinement.

---

## known gaps

- **missed `reaction_add`**: no self-healing in the watcher; reaction exists on discord but no `ReactionDocument` is created. `ccboard recount <id>` corrects this per-entry; `ccboard recover` scans channel history scoped to channels with existing entries.
- **missed `reaction_clear` aggregate**: individual users who re-react self-heal, but phantom votes from users who don't return persist until `ccboard recount <id>` or `ccboard recount` (guild-wide) runs over the entry.
- **`effective_author_id` re-resolution**: once set (or left None) during backfill, attribution is never revisited. no command or automatic path exists to re-resolve.
- **config weight retroactive recalculation**: changing emoji weights leaves existing `ReactionDocument.point_value` snapshots at old values. self-healing via three paths: (1) same-emoji re-react refreshes `point_value` and stamps `last_recounted_at` (watcher); (2) `ccboard recount <link> --confirm` re-snapshots every stale active record on one entry; (3) `ccboard recount --confirm` (no link) runs `reconcile_guild` which iterates all entries and inherits the staleness predicate for free.

---

## metadata

```yaml
last_updated: 2026-12-24
status: conversion tooling available, production cutover pending
```
