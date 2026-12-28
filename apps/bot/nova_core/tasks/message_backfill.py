# SPDX-License-Identifier: Apache-2.0
"""nova_core.tasks.message_backfill | message backfill task."""

from datetime import UTC, datetime, timedelta

import discord
import structlog
from discord import Object
from discord.utils import time_snowflake

from nova_core.client import intake, retention
from nova_core.client.core import bot, config
from nova_core.client.messages import _get_repo, build_message_doc
from nova_core.tasks.base import BaseTask


logger = structlog.stdlib.get_logger(__name__)


class MessageBackfillTask(BaseTask):
    """one-shot task that runs at startup to backfill messages missed while the bot was offline.

    for each text channel in authorized guilds (excluding the logs channel), queries the
    latest stored message_id and fetches anything newer from the Discord API. runs once
    immediately on start, then idles indefinitely.
    """

    name: str = 'MessageBackfillTask'
    interval: timedelta | None = None  # dynamic schedule - run once then idle
    run_immediately: bool = True

    RECENT_HISTORY_LIMIT: int | None = None

    async def on_start(self) -> None:
        await config.wait_for_load()
        await bot.wait_until_ready()

    async def next_run(self):
        # after the initial run_immediately execution, return a far-future datetime to idle
        from datetime import datetime

        return datetime.now().astimezone() + timedelta(days=36500)

    async def _collect_channels(self, guild: discord.Guild, logs_channel_id: int, me: discord.Member) -> list[discord.TextChannel | discord.Thread]:
        """return all readable text channels and active threads, excluding logs."""
        channels: list[discord.TextChannel | discord.Thread] = []

        for channel in guild.channels:
            if not isinstance(channel, discord.TextChannel):
                continue
            if channel.id == logs_channel_id:
                continue
            if not channel.permissions_for(me).read_message_history:
                continue
            channels.append(channel)

        # active threads are not included in guild.channels
        try:
            for thread in await guild.active_threads():
                if thread.parent_id == logs_channel_id:
                    continue
                if not thread.permissions_for(me).read_message_history:
                    continue
                channels.append(thread)
        except Exception as err:
            logger.warning(f'backfill: could not fetch active threads for guild {guild.id}: {err}')

        return channels

    async def run(self) -> None:
        """backfill all text channels and active threads across all valid guilds."""
        total_new = 0
        total_channels = 0
        logger.debug('backfill: starting')

        for guild_id in config.valid_guilds:
            if not intake.enabled(guild_id):
                continue
            guild = bot.get_guild(guild_id)
            if guild is None:
                logger.warning(f'backfill: guild {guild_id} not in cache, skipping')
                continue

            try:
                gc = config.guild(guild_id)
            except Exception as err:
                logger.debug(f'backfill: guild {guild_id} config unavailable: {err}')
                continue

            me = guild.me
            if me is None:
                continue

            channels = await self._collect_channels(guild, gc.channels.logs, me)

            for channel in channels:
                count = await self._backfill_channel(guild_id, channel)
                total_new += count
                total_channels += 1
                await self._reconcile_recent_channel(guild_id, channel)

        logger.debug(f'backfill complete: {total_new} new messages stored across {total_channels} channels')

    async def _backfill_channel(self, guild_id: int, channel: discord.TextChannel | discord.Thread) -> int:
        """fetch and store any messages newer than the last stored message_id in this channel.

        returns the number of new messages stored.
        """
        if not intake.allows_channel(guild_id, channel):
            return 0
        repo = _get_repo()
        count = 0

        channel_label = f'#{channel.name} ({channel.id})'
        try:
            latest_id = await repo.get_latest_in_channel(guild_id, channel.id)
        except Exception as err:
            logger.warning(f'backfill: could not query latest message for channel {channel.id}: {err}')
            return 0

        before = retention.cutoff(guild_id)
        if before:
            latest_id = max(latest_id or 0, time_snowflake(datetime.fromtimestamp(before, tz=UTC)) - 1)
        logger.debug(f'backfill: scanning {channel_label} after {latest_id}')

        if not intake.allows_channel(guild_id, channel):
            return 0
        try:
            options = {'after': discord.Object(id=latest_id)} if latest_id is not None else {}
            history = channel.history(oldest_first=True, limit=None, **options)

            async for message in history:
                if not intake.allows_channel(guild_id, channel):
                    return count
                if await self._reconcile_message(guild_id, message, refresh_all=False):
                    count += 1

        except discord.Forbidden:
            logger.debug(f'backfill: no permission to read history in {channel_label}')
        except Exception as err:
            logger.warning(f'backfill: error reading {channel_label}: {err}')

        logger.debug(f'backfill: stored {count} new messages from {channel_label}')

        return count

    async def _reconcile_recent_channel(self, guild_id: int, channel: discord.TextChannel | discord.Thread, lookback: timedelta | None = None) -> int:
        """force a recent lookback on a channel to pick up edits and reactions."""

        lookback = lookback or timedelta(hours=24)
        if not intake.allows_channel(guild_id, channel):
            return 0
        repo = _get_repo()
        count = 0

        channel_label = f'#{channel.name} ({channel.id})'
        since = max(datetime.now(tz=UTC) - lookback, datetime.fromtimestamp(retention.cutoff(guild_id), tz=UTC))
        logger.debug(f'backfill: reconciling recent activity in {channel_label} (last {lookback})')
        after = Object(id=time_snowflake(since))

        seen_ids: set[int] = set()
        try:
            history = channel.history(after=after, oldest_first=True, limit=self.RECENT_HISTORY_LIMIT)
            async for message in history:
                if not intake.allows_channel(guild_id, channel):
                    return count
                seen_ids.add(message.id)
                if await self._reconcile_message(guild_id, message):
                    count += 1
        except discord.Forbidden:
            logger.debug(f'backfill: no permission to read recent history in {channel_label}')
            return count
        except Exception as err:
            logger.warning(f'backfill: error reconciling {channel_label}: {err}')

            return count

        if not intake.allows_channel(guild_id, channel):
            return count
        stored_window_ids = await repo.get_message_ids_in_window(guild_id, channel.id, int(since.timestamp()), int(datetime.now(tz=UTC).timestamp()))
        missing = [mid for mid in stored_window_ids if mid not in seen_ids]
        if missing and intake.allows_channel(guild_id, channel):
            deleted_at = int(datetime.now(tz=UTC).timestamp())
            await repo.mark_bulk_deleted(missing, deleted_at)
            await retention.original_deleted(guild_id, missing)
        if count > 0 or missing:
            logger.debug(f'backfill: reconciled {count} recent messages from {channel_label}')

        return count

    async def _reconcile_message(self, guild_id: int, message: discord.Message, *, refresh_all: bool = True) -> bool:
        """store the latest message and reconcile eligible board sources."""

        if not intake.allows_message(guild_id, message):
            return False
        try:
            doc = await build_message_doc(message)
            if not intake.allows_message(guild_id, message):
                return False
            await _get_repo().upsert(doc)
        except Exception:
            logger.exception(f'backfill: failed to reconcile message {message.id} in channel {message.channel.id}')
            return False
        if config.guild(guild_id).ccboard.enabled:
            try:
                await reconcile_board_message(guild_id, message, refresh_all=refresh_all)
            except Exception:
                logger.exception(f'backfill: board check failed for message {message.id}')
        return True


async def reconcile_board_message(guild_id: int, message: discord.Message, *, refresh_all: bool = True) -> None:
    """discover originals and check tracked votes without forcing an unchanged edit."""
    from nova_core import ccboard
    from nova_core.ccboard import guards
    from nova_core.ccboard.reconcile import reconcile_link
    from nova_core.client.util import format_message_link

    if guild_id in guards.running or not intake.allows_message(guild_id, message):
        return
    cfg = config.guild(guild_id).ccboard
    if not cfg.enabled or not cfg.emojis or ccboard._entry_repo is None or ccboard._reaction_repo is None:
        return
    candidate = any(str(reaction.emoji) in cfg.emojis for reaction in message.reactions)
    if not candidate:
        if not refresh_all:
            return
        # an empty reaction list can mean the last vote was removed while offline
        repo = ccboard._entry_repo
        if not await repo.get(message.id) and not (message.author.bot and (await repo.get_by_starboard_message(message.id) or await repo.get_by_display_message(message.id))):
            return
    link = format_message_link(guild_id, message.channel.id, message.id)
    result = await reconcile_link(message.guild.me, link, dry_run=False, discover=candidate)
    if result.user_error:
        logger.debug(f'ccboard: skipped backfill for {message.id} reason={result.user_error}')


async def board_channels(guild: discord.Guild) -> list[int]:
    """include readable channels and active threads even before their first board entry."""
    channels = await message_backfill_task._collect_channels(guild, config.guild(guild.id).channels.logs, guild.me)
    return [channel.id for channel in channels if intake.allows_channel(guild.id, channel)]


class BoardScanTask(BaseTask):
    """rotate through recent channel history, independently of the message archive cursor."""

    name = 'CCBoardScan'
    interval = timedelta(minutes=1)
    run_immediately = False

    def __init__(self):
        super().__init__()
        self.pending: dict[int, list[tuple[int, int]]] = {}

    async def on_start(self) -> None:
        await config.wait_for_load()
        await bot.wait_until_ready()

    async def run(self) -> None:
        for guild_id in list(config.valid_guilds):
            if not intake.enabled(guild_id) or not config.guild(guild_id).ccboard.enabled:
                self.pending.pop(guild_id, None)
                continue
            guild = bot.get_guild(guild_id)
            if not guild or not guild.me:
                continue
            try:
                await self.scan_page(guild)
            except Exception:
                logger.exception(f'[{guild!s}] ccboard history scan failed')

    async def scan_page(self, guild: discord.Guild) -> None:
        queue = self.pending.setdefault(guild.id, [])
        if not queue:
            before = time_snowflake(datetime.now(UTC))
            queue.extend((channel_id, before) for channel_id in await board_channels(guild))
        if not queue:
            return
        channel_id, before = queue.pop(0)
        channel = bot.get_channel(channel_id)
        if not intake.allows_channel(guild.id, channel):
            return
        since = max(datetime.now(UTC) - timedelta(days=30), datetime.fromtimestamp(retention.cutoff(guild.id), tz=UTC))
        after = time_snowflake(since)
        if before <= after:
            return
        page = [message async for message in channel.history(limit=100, before=Object(id=before), after=Object(id=after), oldest_first=False)]
        if len(page) == 100:
            queue.append((channel_id, page[-1].id))
        for message in page:
            if not intake.allows_channel(guild.id, channel):
                return
            try:
                await reconcile_board_message(guild.id, message)
            except Exception:
                logger.exception(f'[{guild!s}] ccboard history check failed for message {message.id}')


board_scan_task = BoardScanTask()

# singleton instance for registration
message_backfill_task = MessageBackfillTask()
