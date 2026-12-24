# commands

slash command modules loaded via the feature manifest system.

## nova_core.commands.cc_stars

`apps/bot/nova_core/commands/cc_stars.py`

nova_core.commands.cc_stars | ccboard star browsing and leaderboards.

## nova_core.commands.debug

`apps/bot/nova_core/commands/debug.py`

nova_core.commands.debug | fun and version commands.

## nova_core.commands.eggs

`apps/bot/nova_core/commands/eggs.py`

nova_core.commands.eggs | egg game slash commands.

### `EggGiftOfferView`

public offer message with accept/decline buttons for egg gifting.

### `EggSelectView`

ephemeral view wrapping _EggSelectMenu.

## nova_core.commands.fix

`apps/bot/nova_core/commands/fix.py`

nova_core.commands.fix | background job functions for repair and maintenance operations.

discord slash commands have been removed; these jobs are invoked via the bridge ops
endpoints or used internally by other subsystems.

#### `job_backfill_channel`

```python
async job_backfill_channel(channel_id: int, guild_id: int, status_msg: discord.Message | None=None, *, reconcile_recent: bool=False, reconcile_lookback: timedelta | None=None, task: MessageBackfillTask | None=None)
```

scan a channel and backfill any messages not already stored.

#### `job_reconcile_guild`

```python
async job_reconcile_guild(guild_id: int, status_msg: discord.Message | None=None, *, lookback: timedelta | None=None)
```

run a full reconciliation pass across all readable channels and threads.

## nova_core.commands.link

`apps/bot/nova_core/commands/link.py`

nova_core.commands.link | link commands.

## nova_core.commands.marker

`apps/bot/nova_core/commands/marker.py`

nova_core.commands.marker | marker commands.

## nova_core.commands.query

`apps/bot/nova_core/commands/query.py`

nova_core.commands.query | query commands.

## nova_core.commands.remind

`apps/bot/nova_core/commands/remind.py`

nova_core.commands.remind | reminder slash commands.

## nova_core.commands.stars

`apps/bot/nova_core/commands/stars.py`

nova_core.commands.stars | stars commands.

## nova_core.commands.time

`apps/bot/nova_core/commands/time.py`

nova_core.commands.time | administrative commands.

## nova_core.commands.wiki

`apps/bot/nova_core/commands/wiki.py`

nova_core.commands.wiki | wiki commands.

#### `build_wiki_embed`

```python
build_wiki_embed(summary: PageSummary, site_info: SiteInfo) -> tuple[discord.Embed, str]
```

build a discord embed representing a wiki page summary; returns (embed, page_url).

### `WikiLinkView`

simple view with a single link button to open a wiki page.

### `WikiLookupView`

paginated view for cycling through wiki search results - persistent across reboots.

#### `WikiLookupView.cleanup`

```python
async WikiLookupView.cleanup(self) -> None
```

remove from db and disable buttons.

## nova_core.commands.year

`apps/bot/nova_core/commands/year.py`

nova_core.commands.year | user commands.

#### `find_marker_link`

```python
async find_marker_link(year: int, channel: TextChannel) -> str
```

resolve and format the jump link to the year marker in a channel.
