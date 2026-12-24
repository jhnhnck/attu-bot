# SPDX-License-Identifier: Apache-2.0
"""nova_core.client.retention | enforce the secondary guild's reviewed history windows."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

import discord
import structlog

from nova_core.client.core import bot, config, db


if TYPE_CHECKING:
    from nova_core.ccboard.documents import BoardEntryDocument
    from nova_core.database.retention import RetentionRepository


logger = structlog.stdlib.get_logger(__name__)
HISTORY_SECONDS = 30 * 86400
LOG_SECONDS = 90 * 86400
_reviews: dict[int, tuple[int, float]] = {}


def repository() -> RetentionRepository:
    # importing board repositories during Starboard startup would load the task scheduler
    from nova_core.database.retention import RetentionRepository

    return RetentionRepository(db.get_db())


def eligible(guild_id: int) -> bool:
    secondary = config.get_guild_by_role('secondary')
    primary = config.get_guild_by_role('primary')
    return bool(secondary and secondary.id == guild_id and primary and primary.id != guild_id and guild_id in config.valid_guilds and guild_id in config.authorized_guilds)


def active(guild_id: int) -> bool:
    return eligible(guild_id) and config.guild(guild_id).retention == '30/90'


def cutoff(guild_id: int) -> int:
    return int(time.time()) - HISTORY_SECONDS if active(guild_id) else 0


async def allow_snapshot(guild_id: int, message_id: int, created_at: int) -> bool:
    if not active(guild_id):
        return True
    repo = repository()
    if await repo.blocked(guild_id, message_id):
        return False
    return created_at >= cutoff(guild_id) or await repo.featured(guild_id, message_id)


async def allow_entry(entry: BoardEntryDocument) -> bool:
    for snapshot in (entry.snapshot, entry.reply_snapshot):
        if snapshot is not None and not await allow_snapshot(entry.guild_id, snapshot.message_id, snapshot.created_at):
            return False
    return True


async def record_log(guild_id: int, message: discord.Message) -> None:
    if not active(guild_id) or message.guild.id != guild_id or message.channel.id != config.guild(guild_id).channels.logs:
        return
    if bot.user and message.author.id == bot.user.id and message.webhook_id is None:
        await repository().record_log(guild_id, message.channel.id, message.id, message.author.id, int(message.created_at.timestamp()))


async def original_deleted(guild_id: int, ids: list[int]) -> None:
    if not active(guild_id):
        return
    from nova_core.ccboard import get_lock

    repo = repository()
    for message_id in ids:
        async with get_lock(message_id):
            if not active(guild_id):
                return
            await repo.forget_source(guild_id, message_id)


async def inventory(guild_id: int) -> dict:
    repo = repository()
    now = int(time.time())
    before = now - HISTORY_SECONDS
    channel_id = config.guild(guild_id).channels.logs
    featured = set()
    unposted = 0
    async for row in repo.board_sources(guild_id):
        if row.get('starboard_message_id'):
            featured.add(row['message_id'])
        elif 0 < row.get('snapshot', {}).get('created_at', 0) < before:
            unposted += 1
    messages = protected = logs = 0
    async for message_id, deleted in repo.candidates(guild_id, before):
        if not deleted and message_id in featured:
            protected += 1
        else:
            messages += 1
    async for _ in repo.due_logs(guild_id, channel_id, now - LOG_SECONDS):
        logs += 1
    _reviews[guild_id] = (channel_id, time.monotonic())
    return {'guild_id': str(guild_id), 'log_channel': str(channel_id), 'policy': config.guild(guild_id).retention, 'messages_due': messages, 'featured_kept': protected, 'unposted_due': unposted, 'log_receipts_due': logs}


def reviewed(guild_id: int) -> bool:
    review = _reviews.get(guild_id)
    if not review or not eligible(guild_id) or review[0] != config.guild(guild_id).channels.logs or time.monotonic() - review[1] >= 900:
        return False
    channel = bot.get_channel(review[0])
    return isinstance(channel, discord.TextChannel) and channel.guild.id == guild_id and not channel.permissions_for(channel.guild.default_role).view_channel


async def expire_history(guild_id: int, repo: RetentionRepository, before: int) -> None:
    from nova_core.ccboard import get_lock

    async for message_id, deleted in repo.candidates(guild_id, before):
        async with get_lock(message_id):
            if not active(guild_id):
                return
            if deleted:
                await repo.forget_source(guild_id, message_id)
            elif await repo.featured(guild_id, message_id):
                continue
            if active(guild_id):
                await repo.expire_message(guild_id, message_id, before)
    async for row in repo.board_sources(guild_id):
        if row.get('starboard_message_id') or not 0 < row.get('snapshot', {}).get('created_at', 0) < before:
            continue
        async with get_lock(row['message_id']):
            if not active(guild_id):
                return
            await repo.expire_unposted(guild_id, row['message_id'], before)


async def expire_logs(guild_id: int, repo: RetentionRepository, before: int) -> None:
    channel_id = config.guild(guild_id).channels.logs
    channel = bot.get_channel(channel_id)
    if not isinstance(channel, discord.TextChannel) or channel.guild.id != guild_id or not bot.user:
        return
    async for row in repo.due_logs(guild_id, channel_id, before):
        if not active(guild_id) or config.guild(guild_id).channels.logs != channel_id:
            return
        if row['author_id'] != bot.user.id:
            continue
        try:
            message = await channel.fetch_message(row['message_id'])
            if not _verified(message, row, before):
                continue
            await message.delete()
        except discord.NotFound as exc:
            if exc.code != 10008:
                continue
        except discord.HTTPException:
            logger.warning(f'[{guild_id}] moderation post expiry delayed', exc_info=True)
            return
        await repo.forget_log(row)


def _verified(message: discord.Message, row: dict, before: int) -> bool:
    guild_id = row['guild_id']
    return (
        active(guild_id)
        and message.guild.id == guild_id
        and config.guild(guild_id).channels.logs == message.channel.id == row['channel_id']
        and message.id == row['message_id']
        and message.webhook_id is None
        and message.author.id == bot.user.id == row['author_id']
        and int(message.created_at.timestamp()) == row['created_at'] < before
    )
