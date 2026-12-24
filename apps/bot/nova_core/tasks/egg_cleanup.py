# SPDX-License-Identifier: Apache-2.0
"""nova_core.tasks.egg_cleanup | egg thread cleanup task."""

from datetime import UTC, datetime, timedelta

import discord
import structlog

from nova_core.client.core import bot, config
from nova_core.tasks.base import BaseTask


logger = structlog.stdlib.get_logger(__name__)


class EggCleanupTask(BaseTask):
    """periodic task that deletes non-egg messages from egg threads.

    runs on a configurable interval (default 6 hours). for each user's egg
    thread, deletes any message older than the cleanup cutoff whose id is not
    tracked in the egg database.
    """

    name: str = 'EggCleanupTask'
    interval: timedelta | None = timedelta(hours=6)  # overridden in on_start() from hatch.toml
    run_immediately: bool = False

    async def on_start(self) -> None:
        await config.wait_for_ready()
        self.interval = timedelta(hours=config.hatch.tuning.cleanup_interval_hours)

    async def run(self) -> None:
        guild_cfg = config.primary()
        if not config.eggs_enabled(guild_cfg.id):
            return
        guild = bot.get_guild(guild_cfg.id)
        if guild is None:
            logger.warning('egg cleanup: primary guild not in cache')
            return

        # local imports to avoid circular deps with tasks/__init__.py
        from nova_core.eggs.hatching import _egg_repo, _egg_user_repo

        cutoff = datetime.now(tz=UTC) - timedelta(hours=config.hatch.tuning.cleanup_cutoff_hours)
        user_docs = await _egg_user_repo.list_all(guild_cfg.id)
        total_deleted = 0

        for user_doc in user_docs:
            if not user_doc.thread_id:
                continue

            thread = bot.get_channel(user_doc.thread_id)
            if thread is None:
                try:
                    thread = await guild.fetch_channel(user_doc.thread_id)
                except discord.NotFound:
                    continue

            if thread.guild.id != guild_cfg.id or not config.eggs_enabled(guild_cfg.id):
                continue

            # build set of known egg message ids for this user
            unhatched = await _egg_repo.list_unhatched(guild_cfg.id, user_doc.user_id)
            hatched = await _egg_repo.list_hatched(guild_cfg.id, user_doc.user_id)
            egg_message_ids: set[int] = {e.message_id for e in unhatched + hatched if e.message_id is not None}

            # oldest-first; break once we reach messages newer than the cutoff
            async for message in thread.history(oldest_first=True, limit=None):  # type: ignore[union-attr]
                if message.created_at.replace(tzinfo=UTC) >= cutoff:
                    break
                if message.id in egg_message_ids:
                    continue
                if message.reactions:
                    logger.debug(f'egg cleanup: skipping message {message.id} (has reactions)')
                    continue
                try:
                    await message.delete()
                    total_deleted += 1
                except (discord.NotFound, discord.Forbidden):
                    pass  # already gone or no permission; continue

        logger.info(f'egg cleanup: deleted {total_deleted} non-egg message(s)')


# singleton instance for registration
egg_cleanup_task = EggCleanupTask()
