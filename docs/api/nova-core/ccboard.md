# ccboard

reaction-based community board (successor to starboard).

## nova_core.ccboard.documents

`apps/bot/nova_core/ccboard/documents.py`

nova_core.ccboard.documents | MongoDB document models for the ccboard feature.

### `ReactionDocument`

MongoDB document for a single ccboard reaction (one per message_id, user_id).

records are never hard-deleted; `removed` is set only on an explicit remove event.
re-reacting with the same emoji refreshes the doc in place; a different emoji
soft-deletes the existing doc and inserts a new one.

#### `credited_author`

```python
credited_author(author_id: int, *, is_bot: bool, effective_author_id: int | None) -> int | None
```

a standalone bot post has no recipient for its points.

### `BoardEntryDocument`

MongoDB document for one tracked message on the ccboard.

snapshot fields (`snapshot`, `reply_snapshot`) are static from first tracking
and are intentionally not refreshed when the source message is edited.

## nova_core.ccboard.repositories

`apps/bot/nova_core/ccboard/repositories.py`

nova_core.ccboard.repositories | MongoDB repository classes for the ccboard feature.

### `ReactionRepository`

repository for ccboard reaction documents (one per message_id, user_id).

records are never hard-deleted; on remove, `removed` is set to True. on re-react with
the same emoji, the existing doc is refreshed in place. on re-react with a different
emoji, the existing doc is soft-deleted and a new one is created.

#### `ReactionRepository.get_active`

```python
async ReactionRepository.get_active(self, message_id: int, user_id: int) -> ReactionDocument | None
```

return the active (`removed=False`) reaction for this user on this message, if any.

#### `ReactionRepository.upsert_active`

```python
async ReactionRepository.upsert_active(self, doc: ReactionDocument) -> None
```

upsert a reaction doc as active. caller is responsible for soft-deleting any prior
different-emoji record before calling this (one-vote enforcement step 8).

#### `ReactionRepository.soft_delete`

```python
async ReactionRepository.soft_delete(self, message_id: int, user_id: int, *, expected_emoji: str | None=None, now: int) -> ReactionDocument | None
```

soft-delete the active reaction for (message_id, user_id).

if `expected_emoji` is provided and the active doc's emoji does not match, returns
None without modifying anything (this is the stale-echo case from spec step 8).
returns the soft-deleted doc on success, or None if no active doc exists.

#### `ReactionRepository.soft_delete_all_for_message`

```python
async ReactionRepository.soft_delete_all_for_message(self, message_id: int, *, now: int) -> int
```

soft-delete every active reaction on this message; returns the number affected.

#### `ReactionRepository.soft_delete_emoji`

```python
async ReactionRepository.soft_delete_emoji(self, message_id: int, emoji_str: str, *, now: int) -> int
```

soft-delete every active reaction with this emoji on this message.

#### `ReactionRepository.aggregate_points`

```python
async ReactionRepository.aggregate_points(self, message_id: int) -> tuple[int, int]
```

return (net_points, positive_points) for active reactions on this message.

#### `ReactionRepository.list_for_message`

```python
async ReactionRepository.list_for_message(self, message_id: int, *, include_removed: bool=True) -> list[ReactionDocument]
```

return all reactions on a message; for /debug ccboard show_reactions.

#### `ReactionRepository.message_ids_with_emoji`

```python
async ReactionRepository.message_ids_with_emoji(self, guild_id: int, emoji_str: str) -> list[int]
```

return distinct message_ids in this guild that have an active reaction with this emoji.

#### `ReactionRepository.leaderboard_most_given`

```python
async ReactionRepository.leaderboard_most_given(self, guild_id: int, limit: int=10, *, cfg: GuildCCBoard | None=None) -> list[dict]
```

top users by count of active positive-point reactions given.

### `EntryRepository`

repository for ccboard entry documents (one per tracked message).

#### `EntryRepository.get_by_display_message`

```python
async EntryRepository.get_by_display_message(self, display_message_id: int) -> BoardEntryDocument | None
```

find an entry whose display_message_ids array contains this id.

#### `EntryRepository.append_display_message_id`

```python
async EntryRepository.append_display_message_id(self, message_id: int, display_message_id: int, *, cap: int=20) -> None
```

push a display message id, keeping only the most recent `cap` entries.

#### `EntryRepository.mark_dirty`

```python
async EntryRepository.mark_dirty(self, message_id: int, *, last_reaction_at: int) -> None
```

called by the watcher on every reaction event; flags the entry for manager pickup.

#### `EntryRepository.mark_synced`

```python
async EntryRepository.mark_synced(self, message_id: int, *, now: int) -> None
```

called by the manager after a successful sync.

#### `EntryRepository.mark_all_dirty`

```python
async EntryRepository.mark_all_dirty(self, guild_id: int) -> int
```

force the manager to rebuild every post in this guild on the next tick (/fix ccboard regen).

#### `EntryRepository.find_settled`

```python
async EntryRepository.find_settled(self, guild_id: int, *, now: int, debounce_seconds: int=60, limit: int=50) -> list[BoardEntryDocument]
```

return up to `limit` dirty entries whose last reaction is at least `debounce_seconds` old.

#### `EntryRepository.get_random`

```python
async EntryRepository.get_random(self, guild_id: int, *, min_positive: int=1, max_positive: int | None=None, author_id: int | None=None, message_ids: list[int] | None=None, require_board_post: bool=True) -> BoardEntryDocument | None
```

return a random entry matching the filters using $sample.

`message_ids`, when provided, restricts to entries with one of these ids -- used by
emoji-filtered random by first calling ReactionRepository.message_ids_with_emoji.
`author_id` matches the credited user, excluding standalone bot posts.
`require_board_post=False` allows lost-message queries (entries below threshold with no board post).

#### `EntryRepository.delete`

```python
async EntryRepository.delete(self, message_id: int) -> bool
```

delete an entry doc; returns True if a document was deleted.

#### `EntryRepository.distinct_channel_ids`

```python
async EntryRepository.distinct_channel_ids(self, guild_id: int) -> list[int]
```

return distinct channel_ids of entries in this guild; used by discover_guild to scope channel scans.

#### `EntryRepository.recent_authors`

```python
async EntryRepository.recent_authors(self, guild_id: int, *, limit: int) -> list[int | None]
```

return recent credit recipients, retaining uncredited posts as streak breaks.

#### `EntryRepository.leaderboard_most_stars`

```python
async EntryRepository.leaderboard_most_stars(self, guild_id: int, limit: int=10, *, cfg: GuildCCBoard | None=None) -> list[dict]
```

top credited users by net points received.

#### `EntryRepository.leaderboard_most_starred`

```python
async EntryRepository.leaderboard_most_starred(self, guild_id: int, limit: int=10, *, cfg: GuildCCBoard | None=None) -> list[dict]
```

top credited users by count of messages on the board.

#### `EntryRepository.leaderboard_top_messages`

```python
async EntryRepository.leaderboard_top_messages(self, guild_id: int, limit: int=10) -> list[BoardEntryDocument]
```

top messages by net points.

#### `EntryRepository.linked_posts`

```python
async EntryRepository.linked_posts(self, guild_id: int) -> list[tuple[int, int]]
```

stable list of original and post IDs for an edit-only pass.

### `MaintenanceRepository`

one durable checkpoint per guild, shared by conversion and linked edits.

## nova_core.ccboard.manager

`apps/bot/nova_core/ccboard/manager.py`

nova_core.ccboard.manager | settled-entry sync task for the ccboard.

### `ManagerTask`

periodically sync settled ccboard entries to discord posts.

the watcher writes is_dirty=True on every reaction event; this task picks up entries
whose last_reaction_at is at least 60s old, creates or edits the discord post,
and clears is_dirty. processing one entry per acquired lock keeps the
watcher's reaction handler and migration commands serialized on the same key.

## nova_core.ccboard.auditor

`apps/bot/nova_core/ccboard/auditor.py`

nova_core.ccboard.auditor | discovery / reconciliation / orphan-cleanup task.

design notes (see docs/features/ccboard.md for the full correctness invariants):
  * every mutating pass takes ccboard.get_lock(message_id) just like the
    watcher and manager
  * any bot-initiated reaction removal goes through the watcher's
    _safe_remove_reaction helper so _pending_bot_removals echo-suppression
    keeps working
  * dry_run=True is the default for any pass that mutates discord state

### `PassResult`

structured result for a single auditor pass invocation.

callers (slash commands, future scheduled invocations) inspect `mutated`
and `summary` to format a user-facing response. `details` carries
per-pass extra fields (counters, sample ids).

#### `collect_live_reactions`

```python
async collect_live_reactions(discord_msg: discord.Message, *, configured_emojis: set[str]) -> tuple[list[_LiveReaction], bool]
```

walk one message's discord reactions and collect user/emoji rows.

returns (rows, partial). `partial` is True if any reaction.users()
iteration failed; callers should skip the remove-side of the diff in
partial mode to avoid wiping real votes from incomplete data.

one-vote enforcement is NOT applied here - caller resolves it after
deciding which rows to keep (self/bot policy, etc).

### `AuditorTask`

auditor for ccboard drift between live discord state and the database.

registered in the scheduler with `interval=None` so it never fires on a
timer; every pass is invoked from a slash command.

#### `AuditorTask.reconcile_entry`

```python
async AuditorTask.reconcile_entry(self, guild_id: int, message_id: int, *, dry_run: bool=True) -> PassResult
```

diff one entry's reactions against live discord; optionally apply.

always takes the per-message lock. dry_run=True (the default)
computes the diff and returns it without mutating anything. partial
discord pagination degrades to add+replace-only so phantom-vote
wipeouts are impossible from incomplete data.

#### `AuditorTask.reconcile_guild`

```python
async AuditorTask.reconcile_guild(self, guild_id: int, *, dry_run: bool=True) -> PassResult
```

reconcile every entry in a guild.

calls reconcile_entry per entry under a 90s per-guild time budget.
guild-wide recount is inherited free - reconcile_entry already
consults cfg.weights_updated_at via the staleness predicate in
_compute_diff, so a weights bump before running this will
re-snapshot every stale active record automatically.

#### `AuditorTask.recount_entry`

```python
async AuditorTask.recount_entry(self, guild_id: int, message_id: int, *, dry_run: bool=True) -> PassResult
```

thin wrapper around `reconcile_entry`.

recount is no longer a separate codepath. `reconcile_entry` always
consults `cfg.weights_updated_at`, and stale records (those whose
`(last_recounted_at or reacted_at) < cfg.weights_updated_at`) flow
through the `to_recount` bucket inside the existing diff. callers
that only care about recount semantics can call this method instead
of `reconcile_entry`; the only difference is the `kind` tag on the
returned `PassResult`, which keeps the slash-command response
readable.

#### `AuditorTask.discover_guild`

```python
async AuditorTask.discover_guild(self, guild_id: int, *, dry_run: bool=True, lookback_days: int=30) -> PassResult
```

scan recently-active channels for missed reactions.

scoped to channels that already have ccboard entries - never performs
an unbounded guild-wide scan (the pre-mortem flagged that as a
high-severity performance risk). for each channel, walks the last
`lookback_days` days of message history; messages with configured-emoji
reactions that have no BoardEntryDocument are counted (dry_run=True)
or created via the watcher's _ensure_entry backfill path (dry_run=False).

rate-limit waits are logged; scan respects a 90s time budget and
reports when exhausted so callers know to re-run.

#### `AuditorTask.cleanup_orphans`

```python
async AuditorTask.cleanup_orphans(self, guild_id: int, *, dry_run: bool=True, grace_days: int=7) -> PassResult
```

scan the ccboard channel for bot-authored posts with no DB twin.

only considers posts older than `grace_days` so freshly-created posts
whose entry write failed are not deleted before the manager retries.
dry_run=True (the default) lists candidates without deleting anything.
every deletion is logged individually regardless of dry_run.

## nova_core.ccboard.builder

`apps/bot/nova_core/ccboard/builder.py`

nova_core.ccboard.builder | rule-pipeline embed builder for ccboard posts.

#### `format_board_user`

```python
format_board_user(user_id: int, display_names: dict[str, str] | None) -> str
```

render a configured name as plain text in a leaderboard or streak description.

#### `build_content`

```python
build_content(entry: BoardEntryDocument, config: GuildCCBoard) -> str
```

bold the score and its label while keeping the message link separate.

#### `rule_base`

```python
rule_base(entry: BoardEntryDocument, config: GuildCCBoard, state: _State) -> _State
```

seed the main embed with author, timestamp, jump url, and color.

#### `rule_reply_context`

```python
rule_reply_context(entry: BoardEntryDocument, config: GuildCCBoard, state: _State) -> _State
```

prepend a quoted-reply embed when the snapshot was a reply

#### `rule_text_content`

```python
rule_text_content(entry: BoardEntryDocument, config: GuildCCBoard, state: _State) -> _State
```

copy the snapshot text into the main embed description.

#### `rule_primary_image`

```python
rule_primary_image(entry: BoardEntryDocument, config: GuildCCBoard, state: _State) -> _State
```

attach the first image attachment to the main embed.

sets `main_embed.url = jump_url` so multi-image galleries render as a single
connected unit on discord - the legacy starboard skipped this and the gallery
rendered as disconnected blocks.

#### `rule_extra_images`

```python
rule_extra_images(entry: BoardEntryDocument, config: GuildCCBoard, state: _State) -> _State
```

promote any additional image attachments into extra embeds.

each extra embed must share `state.jump_url` so discord groups them into the
same gallery as the main embed.

#### `rule_link_previews`

```python
rule_link_previews(entry: BoardEntryDocument, config: GuildCCBoard, state: _State) -> _State
```

hydrate stored embed metadata.

simple previews (description-only or image-only) merge into the main embed;
richer ones (with title, fields, author, footer) become extra embeds.

#### `rule_sticker`

```python
rule_sticker(entry: BoardEntryDocument, config: GuildCCBoard, state: _State) -> _State
```

surface sticker-only messages using the cdn url as the image.

#### `rule_voice_memo`

```python
rule_voice_memo(entry: BoardEntryDocument, config: GuildCCBoard, state: _State) -> _State
```

recognize voice memos and replace the empty preview with a notice.

#### `rule_gif`

```python
rule_gif(entry: BoardEntryDocument, config: GuildCCBoard, state: _State) -> _State
```

hoist gif/gifv embeds to use the actual gif url instead of the png proxy.

#### `rule_forwarded`

```python
rule_forwarded(entry: BoardEntryDocument, config: GuildCCBoard, state: _State) -> _State
```

tag forwarded messages with a footer marker.

#### `build_embeds`

```python
build_embeds(entry: BoardEntryDocument, config: GuildCCBoard) -> list[discord.Embed]
```

run the rule pipeline and return the full embed list for one ccboard entry.

rules are pure: each takes (entry, config, state) and returns the updated state.
the final list is `[reply_embed?, main_embed, *extra_embeds]`. all embeds in a
multi-image gallery share `main_embed.url == jump_url` so discord groups them
visually - this is the regression fix versus the legacy starboard.

## nova_core.ccboard.watcher

`apps/bot/nova_core/ccboard/watcher.py`

nova_core.ccboard.watcher | reaction event handlers for the ccboard system.

#### `board_reply_context`

```python
async board_reply_context(snapshot: MessageDocument, reply: MessageDocument | None, *, legacy: StarboardRepository | None=None) -> MessageDocument | None
```

quote the original behind a board post or /stars display without changing vote attribution.

#### `handle_reaction_add`

```python
async handle_reaction_add(guild_id: int, channel_id: int, message_id: int, user_id: int, emoji_str: str, is_burst: bool, is_bot: bool) -> None
```

process a raw_reaction_add event for a configured ccboard emoji.

follows the 10-step flow: redirect resolution, snapshot backfill, self-star
auto-remove, one-vote enforcement, upsert, recompute.

#### `handle_reaction_remove`

```python
async handle_reaction_remove(guild_id: int, channel_id: int, message_id: int, user_id: int, emoji_str: str) -> None
```

process a raw_reaction_remove event for a configured ccboard emoji.

#### `handle_reaction_clear`

```python
async handle_reaction_clear(guild_id: int, channel_id: int, message_id: int) -> None
```

process a raw_reaction_clear event - all emojis cleared on a message.

#### `handle_reaction_clear_emoji`

```python
async handle_reaction_clear_emoji(guild_id: int, channel_id: int, message_id: int, emoji_str: str) -> None
```

process a raw_reaction_clear_emoji event - one emoji cleared on a message.

## nova_core.ccboard.migration

`apps/bot/nova_core/ccboard/migration.py`

nova_core.ccboard.migration | one-shot starboard -> ccboard data migration.

#### `job_convert_starboard_to_ccboard`

```python
async job_convert_starboard_to_ccboard(guild_id: int, status_msg: discord.Message | None=None, *, dry_run: bool=False, paused_config: GuildConfig | None=None) -> dict[str, int]
```

one-shot migration: copy starboard records into ccboard_reactions + ccboard_entries.

idempotent: re-running yields the same final state because every write is an upsert
and last_synced_at / starboard_message_id are preserved on existing entries.

dry runs use stored snapshots only. operator calls require a stable, paused configuration.
