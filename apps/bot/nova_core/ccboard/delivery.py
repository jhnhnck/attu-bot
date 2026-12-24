# SPDX-License-Identifier: Apache-2.0
"""nova_core.ccboard.delivery | publish board snapshots with their original mp4 attachments."""

from collections.abc import Awaitable, Callable, Sequence
from contextlib import ExitStack
from pathlib import PurePosixPath
from urllib.parse import urlsplit

import discord
import structlog
from aiohttp import ClientError

from nova_core.ccboard.builder import build_content, build_embeds
from nova_core.ccboard.documents import BoardEntryDocument
from nova_core.config import GuildCCBoard


logger = structlog.stdlib.get_logger(__name__)


def _videos(entry: BoardEntryDocument) -> list[dict]:
    return [item for item in entry.snapshot.content.attachments if item.get('content_type') == 'video/mp4' or (item.get('filename') or '').lower().endswith('.mp4')]


def has_video(entry: BoardEntryDocument) -> bool:
    return bool(_videos(entry))


def _matches(item: dict, attachment: discord.Attachment) -> bool:
    return item.get('filename') == attachment.filename and item.get('size', attachment.size) == attachment.size


def _matches_source(item: dict, attachment: discord.Attachment) -> bool:
    # board uploads get new IDs, but the source must still match the snapshot
    parent = PurePosixPath(urlsplit(item.get('url') or '').path).parent.name
    return _matches(item, attachment) and (not parent.isdecimal() or int(parent) == attachment.id)


async def _download(entry: BoardEntryDocument, guild: discord.Guild, missing: list[dict], stack: ExitStack) -> list[discord.File]:
    """refresh signed URLs from the source and ignore attachments added after the snapshot."""
    try:
        channel = guild.get_channel_or_thread(entry.channel_id) or await guild.fetch_channel(entry.channel_id)
        message = await channel.fetch_message(entry.message_id)
    except (discord.DiscordException, ClientError, OSError):
        logger.warning(f'ccboard: video source unavailable for message {entry.message_id}', exc_info=True)
        return []

    files = []
    for attachment in message.attachments:
        match = next((item for item in missing if _matches_source(item, attachment)), None)
        if not match or attachment.size > guild.filesize_limit:
            continue
        missing.remove(match)
        try:
            file = await attachment.to_file(spoiler=attachment.is_spoiler())
        except (discord.DiscordException, ClientError, OSError):
            logger.warning(f'ccboard: video {attachment.id} unavailable for message {entry.message_id}', exc_info=True)
            continue
        stack.callback(file.close)
        files.append(file)
    return files


async def deliver(
    entry: BoardEntryDocument,
    cfg: GuildCCBoard,
    guild: discord.Guild,
    send: Callable[..., Awaitable],
    *,
    existing: Sequence[discord.Attachment] = (),
    **kwargs,
) -> discord.Message | None:
    """send or edit one message, retaining uploads across retries and score changes."""
    missing = _videos(entry)
    for attachment in existing:
        match = next((item for item in missing if _matches(item, attachment)), None)
        if match:
            missing.remove(match)
    missing = [item for item in missing if (item.get('size') or 0) <= guild.filesize_limit][: max(0, 10 - len(existing))]
    kwargs.update(content=build_content(entry, cfg), allowed_mentions=discord.AllowedMentions.none())
    with ExitStack() as stack:
        if missing and guild.id == entry.guild_id:
            files = await _download(entry, guild, missing, stack)
            if files:
                try:
                    return await send(**kwargs, embeds=build_embeds(entry, cfg, has_files=True), files=files)
                except discord.HTTPException as err:
                    if err.status != 413 and err.code != 40005:
                        raise
                    logger.warning(f'ccboard: upload too large for message {entry.message_id}', exc_info=True)
        return await send(**kwargs, embeds=build_embeds(entry, cfg, has_files=bool(existing)))


async def edit_post(entry: BoardEntryDocument, cfg: GuildCCBoard, channel, post: int) -> None:
    """pycord needs a full message to retain existing attachments during multipart edits."""
    if has_video(entry):
        message = await channel.fetch_message(post)
        await deliver(entry, cfg, channel.guild, message.edit, existing=message.attachments)
    else:
        await deliver(entry, cfg, channel.guild, channel.get_partial_message(post).edit)
