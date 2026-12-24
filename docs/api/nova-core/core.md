# core

entry point, config, and manifest.

## nova_core.loader

`apps/bot/nova_core/loader.py`

nova_core.loader | feature manifest loader.

### `FeatureContext`

orchestrates loading and wiring of feature manifests.

all four resources (bot, scheduler, config, db) are stored as instance attrs
and threaded through the wire methods so features never need to import singletons.

#### `FeatureContext.load_base`

```python
FeatureContext.load_base(self, specs) -> None
```

load base package specs in order; each spec wires tasks and setup.

#### `FeatureContext.load_all`

```python
FeatureContext.load_all(self, enabled: list[str]) -> None
```

import and load all enabled feature packages by dotted module path.

#### `FeatureContext.load_feature`

```python
FeatureContext.load_feature(self, manifest: FeatureManifest, _mod=None) -> None
```

wire all declared surfaces of a single feature manifest.

#### `FeatureContext.drain_migrations`

```python
FeatureContext.drain_migrations(self) -> list
```

return accumulated migrations in feature declaration order and clear the list.

## nova_core.manifest

`apps/bot/nova_core/manifest.py`

nova_core.manifest | feature manifest dataclass.

### `FeatureManifest`

manifest declaring all wiring for a loadable feature package.

## nova_core.config

`apps/bot/nova_core/config.py`

nova_core.config | handles setup and bot configuration.

#### `GuildEpoch.get_rollover_time`

```python
GuildEpoch.get_rollover_time(self) -> datetime.time
```

get rollover time as a datetime.time object with timezone.

### `GuildCCBoard`

ccboard config - replacement reaction-board with signed emoji weights and attribution.

when `enabled` is False, the legacy starboard remains active and ccboard is dormant.
on the False -> True transition, the bot reloads the ccboard extension and re-syncs
slash commands so the new /stars and /fix ccboard commands take effect.

#### `GuildCCBoard.counted_votes`

```python
GuildCCBoard.counted_votes(self, votes: dict[int, int], credited_id: int) -> dict[int, int]
```

choose one signed weight per person without discarding the other accounts' reactions.

#### `GuildCCBoard.reaction_points`

```python
GuildCCBoard.reaction_points(self, emoji: str, *, is_super: bool) -> int
```

increase the magnitude of a super vote without changing its direction.

#### `GuildCCBoard.qualifies_for_post`

```python
GuildCCBoard.qualifies_for_post(self, *, positive_points: int, net_points: int) -> bool
```

either side can qualify before opposing votes cancel in the displayed score.

#### `GuildCCBoard.is_excluded`

```python
GuildCCBoard.is_excluded(self, message_id: int) -> bool
```

protect both the original and its historical board post.

### `NovaConfig`

three-phase init: on_init loads the config file, on_load reads from MongoDB, on_ready runs after bot connects.

#### `NovaConfig.get_guild_by_role`

```python
NovaConfig.get_guild_by_role(self, role: str) -> 'GuildEntry | None'
```

return the first guild entry matching `role`, or None if not found.

#### `NovaConfig.feature_config`

```python
NovaConfig.feature_config(self, name: str) -> dict
```

return the [features.<name>] subtable as a plain dict, or {} if absent.

#### `NovaConfig.load_globals`

```python
async NovaConfig.load_globals(self)
```

reload system config from database (for runtime updates only).

NOTE: during startup, system config is loaded directly in on_load() to avoid
redundant database queries; this method is only used for runtime reloads.

## nova_core.client.core

`apps/bot/nova_core/client/core.py`

nova_core.client.core | core singleton objects.

## nova_core.client.events

`apps/bot/nova_core/client/events.py`

nova_core.client.events | bot event handlers.

## nova_core.client.calendar

`apps/bot/nova_core/client/calendar.py`

nova_core.client.calendar | calendar utils.

#### `haracalnde_date`

```python
async haracalnde_date(timestamp: int, guild: int | None=None) -> str
```

convert a unix timestamp to a formatted Haracalnde date string.

returns strings like '15-3 5 PC' (day-month year ERA). uses actual year spans
from the database to handle historically variable year lengths. returns
'Paused at N PC' when the calendar is paused.

## nova_core.client.embeds

`apps/bot/nova_core/client/embeds.py`

nova_core.client.embeds | embed utilities.

#### `ui_emoji`

```python
ui_emoji(name: str, fallback: str='') -> str
```

format a custom UI emoji from the theme config, or return fallback.

#### `make_embed`

```python
make_embed(title: str | None=None, *, description: str | None=None, url: str | None=None, color: int | Color | None=None, footer: str | None=None, thumbnail: str | None=None, author_name: str | None=None, author_icon_url: str | None=None, author_url: str | None=None, timestamp: bool | datetime=True) -> Embed
```

create a discord embed with standard defaults.

args:
    title: optional embed title
    description: optional embed description
    url: optional url to link from the title
    color: embed color; defaults to theme_color()
    footer: optional footer text
    thumbnail: optional thumbnail image url
    author_name: optional author display name shown above the title
    author_icon_url: optional icon shown next to the author name
    author_url: optional url to link from the author name
    timestamp: if True, uses current utc time; pass a datetime to use a specific time; False to omit

## nova_core.client.markers

`apps/bot/nova_core/client/markers.py`

nova_core.client.markers | year marker resolution and override storage.

#### `has_year_marker`

```python
has_year_marker(year: int, content: str) -> bool
```

return True if message content looks like a year header for the given year.

matches the bot's format_year_line output OR a human-authored year header
of the form: (repeated char) (Year? <N> PC?) (repeated char)

### `ResolvedMarker`

result of resolving the marker for a (guild, channel, year) triple.

#### `resolve_marker`

```python
async resolve_marker(guild: int, channel: int, year: int) -> ResolvedMarker
```

resolve the canonical marker message for a (guild, channel, year) triple.

resolution order:
1. admin override in year_markers collection
2. bot rollover header in messages (format_year_line match)
3. authorized marker-author header message
4. first chronological message in the year window
5. primary lore channel's marker (cross-channel fallback)

returns ResolvedMarker with source='none' and message=0 if nothing found.

### `YearMarker`

admin override marker stored in year_markers collection.

#### `YearMarker.save`

```python
async YearMarker.save(self)
```

save this override marker to MongoDB.

#### `YearMarker.update`

```python
async YearMarker.update(self, **kwargs)
```

update specific fields and persist to database.

#### `YearMarker.delete`

```python
async YearMarker.delete(self)
```

delete this override marker.

#### `YearMarker.get`

```python
async YearMarker.get(cls, channel: int, year: int) -> 'YearMarker | None'
```

get override by channel and year.

#### `YearMarker.get_any`

```python
async YearMarker.get_any(cls, guild: int, year: int) -> 'YearMarker | None'
```

get any override for a guild+year.

#### `YearMarker.total`

```python
async YearMarker.total(cls, guild: int | None=None) -> int
```

count total override markers for a guild.

#### `YearMarker.timestamp`

```python
async YearMarker.timestamp(cls, year: int, guild: int | None=None) -> int | None
```

get timestamp from an override marker snowflake, or None if no override exists.

#### `YearMarker.mark`

```python
async YearMarker.mark(cls, year: int, message_id: int, channel: int | None=None, guild: int | None=None)
```

store a bot rollover message as an exact override marker.

#### `YearMarker.all_for_guild`

```python
async YearMarker.all_for_guild(cls, guild: int) -> list['YearMarker']
```

list all override markers for a guild.

#### `YearMarker.get_or_create`

```python
async YearMarker.get_or_create(cls, guild: int, channel: int, year: int, message: int) -> tuple['YearMarker', bool]
```

get or create an override marker. returns (marker, created).

#### `YearMarker.exists`

```python
async YearMarker.exists(cls, channel: int, year: int) -> bool
```

check if an override exists for the given channel and year.

## nova_core.client.messages

`apps/bot/nova_core/client/messages.py`

nova_core.client.messages | message tracking.

#### `is_forward`

```python
is_forward(message: Message) -> bool
```

recognize forwards even when the reference or snapshot is unavailable.

#### `build_message_doc`

```python
async build_message_doc(message: Message, *, archive_files: bool=True) -> MessageDocument
```

build a MessageDocument from a pycord Message object.

#### `store_message`

```python
async store_message(message: Message) -> None
```

persist a message to MongoDB. called from on_message.

#### `log_edit`

```python
async log_edit(payload: RawMessageUpdateEvent) -> None
```

post a message-edited embed to the guild's logs channel.

#### `log_delete`

```python
async log_delete(payload: RawMessageDeleteEvent) -> None
```

post a message-deleted embed to the guild's logs channel.

#### `log_bulk_delete`

```python
async log_bulk_delete(payload: RawBulkMessageDeleteEvent) -> None
```

post a bulk-delete summary embed to the guild's logs channel.

## nova_core.client.migrations

`apps/bot/nova_core/client/migrations.py`

nova_core.client.migrations | configuration migrations.

### `MigrationError`

raised when a migration fails; signals the bot should not continue initializing.

#### `run_pending_migrations`

```python
async run_pending_migrations(*, stage: str='load') -> None
```

run all pending migrations for the given stage, re-reading the db version after each step.

#### `migration_bootstrap`

```python
async migration_bootstrap()
```

bootstrap migration for fresh databases.

#### `migration_backfill_years`

```python
async migration_backfill_years()
```

backfill Year documents from existing YearMarker timestamps.

#### `migration_fix_year_data`

```python
async migration_fix_year_data()
```

fix year data: strip markdown headings, regenerate missing symbols, finalize past years.

#### `migration_add_guild_to_markers`

```python
async migration_add_guild_to_markers()
```

add guild field to year markers and remove obsolete guild-proxy markers.

previously, a dummy marker was stored with channel=guild_id as a timestamp
reference. all real per-channel markers lacked a guild field, making
all_for_guild() unable to find them. this migration:
  - adds guild to every real per-channel marker
  - deletes the obsolete guild-proxy markers (channel == guild_id)

#### `migration_2_3_0`

```python
async migration_2_3_0()
```

config file format updated: secrets and connection settings moved from env vars into TOML.

#### `migration_2_4_0`

```python
async migration_2_4_0()
```

adds weekly database backup task.

#### `migration_fix_thread_parent_ids`

```python
async migration_fix_thread_parent_ids()
```

backfill parent_channel_id on stored messages that were sent in threads.

previous attempts (2.4.1 and 2.4.2) ran during on_load() before the bot's
channel cache was populated, so all thread channels were skipped. this migration
runs during on_ready() when active threads are fully cached.

superseded by 2.4.4 which also covers archived threads via the API.

#### `migration_fix_thread_parent_ids_archived`

```python
async migration_fix_thread_parent_ids_archived()
```

backfill parent_channel_id for messages in archived threads.

migration 2.4.3 only covered threads still in the bot's active cache.
archived threads are evicted from the cache and were skipped, leaving their
messages with parent_channel_id=None. this migration fetches all threads
(active + archived public + archived private) for every text channel in each
authorized guild via the Discord API, builds a complete thread->parent map,
and applies it to any remaining unfixed messages.

#### `migration_drop_formatted`

```python
async migration_drop_formatted()
```

remove the `formatted` field from all Year documents.

`formatted` was the pre-computed year header string (e.g. '<<< Year 5 PC <<<').
it is now generated on demand via `format_year_line(year)` wherever needed, so
storing it is redundant and makes the schema harder to maintain.

#### `migration_purge_markers`

```python
async migration_purge_markers()
```

remove all existing year marker overrides.

the new marker resolver derives markers dynamically from stored messages,
so persisted overrides are no longer needed as a baseline. any overrides
that still need to exist can be re-created via /marker save or the web UI.

#### `migration_restructure_messages`

```python
async migration_restructure_messages()
```

reshape MessageDocument flat fields into sub-documents.

groups the previously flat author, content, and cross-reference fields
into nested sub-documents for a more organized and extensible schema:
  - author_id, author_name, author_bot  ->  author: {id, name, bot}
  - content (str), attachments, embeds, sticker_ids  ->  content: {text, attachments, embeds, sticker_ids}
  - reference_id, starboard_reference_id  ->  refs: {reply_to, starboard_post}

#### `migration_2_5_3`

```python
async migration_2_5_3()
```

guild config: primary/secondary keys replace authorized list in attu-bot.toml.

#### `migration_seed_ui_emojis`

```python
async migration_seed_ui_emojis()
```

seed ui_emojis on ThemeDocument with the previously hardcoded emoji IDs.

#### `migration_target_signals`

```python
async migration_target_signals()
```

add target field to reload signals; drop legacy index and purge untargeted docs.

the (signal_type, guild_id) index is replaced by (target, signal_type, guild_id) so
bot and ingestor consumers can each drain only their own queue. legacy untargeted
signals are purged here; init_indexes() builds the new index on the next startup.

## nova_core.client.util

`apps/bot/nova_core/client/util.py`

nova_core.client.util | generic utils.

#### `has_announcements_role`

```python
has_announcements_role(ctx: Context) -> bool
```

return True if the invoking member holds the configured announcements role.

#### `webhook_logging`

```python
webhook_logging(scope: structlog.stdlib.BoundLogger) -> Callable
```

catch exceptions and forward them to the error webhook.

intentionally does not re-raise; the scheduler's own handler is not needed
when the webhook already captures the error.

#### `event_log_context`

```python
event_log_context(**fields: object) -> Iterator[None]
```

bind structlog contextvars for the duration of an event handler body.

listen-style event handlers don't go through bot.before_invoke/after_invoke, so they need
explicit binding. unbinds on exit so context doesn't leak into other tasks sharing the loop.

#### `theme_color`

```python
theme_color() -> int
```

return the bot theme color as an int, falling back to blurple

#### `shift_hue`

```python
shift_hue(hex_color: str, degrees: float=1.0) -> str
```

shift the hue of a hex color by the given number of degrees and return a new hex string

## nova_core.client.years

`apps/bot/nova_core/client/years.py`

nova_core.client.years | year model for calendar data storage.

### `Year`

year runtime model - represents a single calendar year for a guild.

#### `Year.save`

```python
async Year.save(self)
```

save this year to MongoDB.

#### `Year.update`

```python
async Year.update(self, **kwargs)
```

update specific fields and persist to database.

#### `Year.delete`

```python
async Year.delete(self)
```

delete this year from database.

#### `Year.to_span`

```python
Year.to_span(self)
```

convert to AttuYearSpan for backward compatibility.

#### `Year.prev`

```python
async Year.prev(self) -> 'Year | None'
```

get the previous year, or None if this is year 1.

#### `Year.next`

```python
async Year.next(self) -> 'Year | None'
```

get the next year, or None if not yet stored.

#### `Year.get`

```python
async Year.get(cls, guild: int, year: int) -> 'Year | None'
```

get year by guild and year number.

#### `Year.total`

```python
async Year.total(cls, guild: int | None=None) -> int
```

count total stored years for a guild.

#### `Year.exists`

```python
async Year.exists(cls, guild: int, year: int) -> bool
```

check if a year record exists.

#### `Year.all_for_guild`

```python
async Year.all_for_guild(cls, guild: int) -> list['Year']
```

get all stored years for a guild, sorted by year ascending.

#### `Year.get_latest`

```python
async Year.get_latest(cls, guild: int) -> 'Year | None'
```

get the most recently stored year for a guild.

#### `Year.create_from_rollover`

```python
async Year.create_from_rollover(cls, guild: int, year: int, start_time: int) -> 'Year'
```

create a new Year record during rollover.

#### `Year.finalize`

```python
async Year.finalize(cls, guild: int, year: int, end_time: int) -> 'Year | None'
```

finalize a year by setting its end_time and computing duration.

## nova_core.client.logo

`apps/bot/nova_core/client/logo.py`

nova_core.client.logo | logo rendering.
