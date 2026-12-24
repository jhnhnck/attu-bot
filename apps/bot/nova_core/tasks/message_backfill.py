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
from nova_core.starboard import _starboard_enabled
from nova_core.starboard.handlers import backfill_message_reactions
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

            await self._reconcile_pending_starred_docs(guild_id)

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
        """fetches a single message, persists it, and refreshes starboard reactions."""

        if not intake.allows_message(guild_id, message):
            return False
        try:
            doc = await build_message_doc(message)
            if not intake.allows_message(guild_id, message):
                return False
            await _get_repo().upsert(doc)
            if (refresh_all or message.reactions) and _starboard_enabled(guild_id) and intake.allows_message(guild_id, message):
                await backfill_message_reactions(message, guild_id)
        except Exception:
            logger.exception(f'backfill: failed to reconcile message {message.id} in channel {message.channel.id}')
            return False
        return True

    async def _reconcile_pending_starred_docs(self, guild_id: int) -> None:
        """re-check starred docs with no starboard post; catches stars added during an outage."""
        from nova_core.starboard.handlers import _get_repo as _get_sb_repo
        from nova_core.starboard.handlers import _sync_starboard_post, backfill_message_reactions

        try:
            guild_config = config.guild(guild_id)
            if not _starboard_enabled(guild_id):
                return
            sb_repo = _get_sb_repo()
            pending = await sb_repo.get_all_pending(guild_id)
        except Exception as err:
            logger.warning(f'backfill: could not fetch pending starred docs for guild {guild_id}: {err}')
            return

        if not pending:
            return

        logger.debug(f'backfill: found {len(pending)} pending starred docs for guild {guild_id}')

        for starred_doc in pending:
            if not _starboard_enabled(guild_id):
                return
            try:
                channel = bot.get_channel(starred_doc.channel_id)
                if not intake.allows_channel(guild_id, channel):
                    continue
                fresh_msg = await channel.fetch_message(starred_doc.message_id)  # type: ignore[union-attr]
                if not intake.allows_message(guild_id, fresh_msg):
                    continue
                await backfill_message_reactions(fresh_msg, guild_id)
                updated = await sb_repo.get(starred_doc.message_id)
                if updated and _starboard_enabled(guild_id) and intake.allows_message(guild_id, fresh_msg):
                    await _sync_starboard_post(guild_id, updated, guild_config)
            except discord.NotFound:
                await sb_repo.mark_source_deleted(starred_doc.message_id)
                logger.info(f'backfill: marked starred doc {starred_doc.message_id} as stale (original message deleted)')
            except Exception as err:
                logger.warning(f'backfill: failed to reconcile pending starred doc {starred_doc.message_id}: {err}')


# singleton instance for registration
message_backfill_task = MessageBackfillTask()
