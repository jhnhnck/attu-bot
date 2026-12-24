# SPDX-License-Identifier: Apache-2.0
"""nova_core.ccboard.delivery | publish board snapshots with their original mp4 attachments."""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from contextlib import ExitStack
from io import BytesIO
from pathlib import PurePosixPath
from urllib.parse import urlsplit

import discord
import httpx
import structlog
from aiohttp import ClientError

from nova_core.ccboard.builder import build_content, build_embeds, video_preview
from nova_core.ccboard.documents import BoardEntryDocument
from nova_core.client import intake
from nova_core.config import GuildCCBoard


logger = structlog.stdlib.get_logger(__name__)


def _videos(entry: BoardEntryDocument) -> list[dict]:
    return [item for item in entry.snapshot.content.attachments if item.get('content_type') == 'video/mp4' or (item.get('filename') or '').lower().endswith('.mp4')]


def has_video(entry: BoardEntryDocument) -> bool:
    return bool(_videos(entry)) or video_preview(entry) is not None


def _matches(item: dict, attachment: discord.Attachment) -> bool:
    return item.get('filename') == attachment.filename and item.get('size', attachment.size) == attachment.size


def _matches_source(item: dict, attachment: discord.Attachment) -> bool:
    # board uploads get new IDs, but the source must still match the snapshot
    parent = PurePosixPath(urlsplit(item.get('url') or '').path).parent.name
    return _matches(item, attachment) and (not parent.isdecimal() or int(parent) == attachment.id)


async def _source(entry: BoardEntryDocument, guild: discord.Guild) -> discord.Message | None:
    try:
        channel = guild.get_channel_or_thread(entry.channel_id) or await guild.fetch_channel(entry.channel_id)
        return await channel.fetch_message(entry.message_id)
    except (discord.DiscordException, ClientError, OSError):
        logger.warning(f'ccboard: video source unavailable for message {entry.message_id}', exc_info=True)
        return None


async def _download(entry: BoardEntryDocument, guild: discord.Guild, missing: list[dict], stack: ExitStack) -> list[discord.File]:
    """refresh signed URLs from the source and ignore attachments added after the snapshot."""
    message = await _source(entry, guild)
    if message is None:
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


async def _read_mp4(url: str, limit: int) -> BytesIO | None:
    """stream a bounded MP4 without credentials or redirects."""
    data = BytesIO()
    async with asyncio.timeout(15), httpx.AsyncClient(trust_env=False, follow_redirects=False) as client, client.stream('GET', url) as response:
        if response.status_code != 200:
            return None
        async for chunk in response.aiter_bytes(chunk_size=65536):
            if data.tell() + len(chunk) > limit:
                return None
            data.write(chunk)
    data.seek(4)
    if data.read(4) != b'ftyp':
        return None
    data.seek(0)
    return data


async def _refresh_preview(entry: BoardEntryDocument, guild: discord.Guild, preview: dict) -> tuple[BoardEntryDocument, dict]:
    """use fresh media for the exact saved link without changing the stored snapshot."""
    message = await _source(entry, guild)
    if message is None:
        return entry, preview
    for embed in message.embeds:
        if embed.url != preview['url']:
            continue
        refreshed = preview.copy()
        if embed.video and embed.video.url:
            refreshed['video_url'] = embed.video.url
        if embed.thumbnail and embed.thumbnail.url:
            refreshed['thumbnail_url'] = embed.thumbnail.url
        rendered = entry.model_copy(deep=True)
        rendered.snapshot.content.embeds = [refreshed]
        return rendered, refreshed
    return entry, preview


async def _preview_file(entry: BoardEntryDocument, guild: discord.Guild, preview: dict, filename: str, stack: ExitStack) -> list[discord.File]:
    link = preview['url']
    url = preview.get('video_url')
    origins = ('https://media.tenor.com/', 'https://media1.tenor.com/') if link.startswith('https://tenor.com/') else ('https://static.klipy.com/',)
    if not url or not url.startswith(origins) or not url.partition('?')[0].lower().endswith('.mp4'):
        return []
    try:
        data = await _read_mp4(url, guild.filesize_limit)
    except (httpx.HTTPError, httpx.InvalidURL, TimeoutError):
        logger.warning(f'ccboard: preview unavailable for message {entry.message_id}', exc_info=True)
        return []
    if data is None:
        return []
    stack.enter_context(data)
    file = discord.File(data, filename=filename)
    stack.callback(file.close)
    return [file]


async def _attachment_files(entry: BoardEntryDocument, guild: discord.Guild, existing: Sequence[discord.Attachment], stack: ExitStack) -> list[discord.File]:
    missing = _videos(entry)
    for attachment in existing:
        match = next((item for item in missing if _matches(item, attachment)), None)
        if match:
            missing.remove(match)
    missing = [item for item in missing if (item.get('size') or 0) <= guild.filesize_limit][: 10 - len(existing)]
    return await _download(entry, guild, missing, stack) if missing else []


def _check_source(entry: BoardEntryDocument, guild: discord.Guild) -> None:
    if not intake.allows_entry(guild.id, entry):
        raise discord.ClientException('board source unavailable for publication')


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
    _check_source(entry, guild)
    kwargs.update(content=build_content(entry, cfg), allowed_mentions=discord.AllowedMentions.none())
    preview = video_preview(entry)
    filename = f'ccboard-{entry.message_id}.mp4'
    uploaded = preview is not None and any(item.filename == filename for item in existing)
    with ExitStack() as stack:
        files = []
        if not uploaded and guild.id == entry.guild_id and len(existing) < 10:
            if preview:
                if not preview.get('video_url'):
                    entry, preview = await _refresh_preview(entry, guild, preview)
                files = await _preview_file(entry, guild, preview, filename, stack)
            else:
                files = await _attachment_files(entry, guild, existing, stack)
        _check_source(entry, guild)
        if files:
            try:
                embeds = build_embeds(entry, cfg, has_files=True, gif_uploaded=preview is not None)
                return await send(**kwargs, embeds=embeds, files=files)
            except discord.HTTPException as err:
                if err.status != 413 and err.code != 40005:
                    raise
                logger.warning(f'ccboard: upload too large for message {entry.message_id}', exc_info=True)
        _check_source(entry, guild)
        return await send(**kwargs, embeds=build_embeds(entry, cfg, has_files=bool(existing), gif_uploaded=uploaded))


async def edit_post(entry: BoardEntryDocument, cfg: GuildCCBoard, channel, post: int) -> None:
    """pycord needs a full message to retain existing attachments during multipart edits."""
    if has_video(entry):
        message = await channel.fetch_message(post)
        await deliver(entry, cfg, channel.guild, message.edit, existing=message.attachments)
    else:
        await deliver(entry, cfg, channel.guild, channel.get_partial_message(post).edit)
