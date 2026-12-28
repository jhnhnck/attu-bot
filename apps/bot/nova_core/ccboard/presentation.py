# SPDX-License-Identifier: Apache-2.0
"""nova_core.ccboard.presentation | message links, attachment captions and stored embeds."""

import mimetypes
import re
from datetime import datetime
from pathlib import Path

import discord


_IMAGE_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp', '.apng'}

_JUMP_URL_RE = re.compile(r'https://discord\.com/channels/(\d+)/(\d+)/(\d+)')


def _parse_color(hex_str: str) -> int:
    """convert '#RRGGBB' hex string to int."""
    return int(hex_str.lstrip('#'), 16)


def _strip_query(url: str) -> str:
    return url.split('?', 1)[0]


def _looks_like_image_url(url: str) -> bool:
    if not url:
        return False
    path = _strip_query(url)
    ext = Path(path.lower()).suffix
    return ext in _IMAGE_EXTENSIONS


def _should_merge_stored_embed(stored: dict) -> bool:
    if not stored.get('description'):
        return False
    if stored.get('title') or stored.get('fields') or stored.get('author_name') or stored.get('footer_text'):  # noqa: SIM103 - multi-condition early return is more readable than a negated compound expression
        return False
    return True


def _hydrate_stored_embed(stored: dict) -> discord.Embed:
    color = stored.get('color')
    embed = discord.Embed(color=color)
    if stored.get('title'):
        embed.title = stored['title']
    if stored.get('description'):
        embed.description = stored['description']
    if stored.get('url'):
        embed.url = stored['url']
    image_url = stored.get('image_url') or stored.get('video_url') or stored.get('thumbnail_url')
    if image_url:
        embed.set_image(url=image_url)
    if stored.get('fields'):
        for field in stored['fields']:
            embed.add_field(name=field['name'], value=field['value'], inline=field.get('inline', False))
    if stored.get('footer_text'):
        embed.set_footer(text=stored['footer_text'], icon_url=stored.get('footer_icon_url'))
    if stored.get('author_name'):
        embed.set_author(
            name=stored['author_name'],
            url=stored.get('author_url'),
            icon_url=stored.get('author_icon_url'),
        )
    timestamp = stored.get('timestamp')
    if timestamp:
        try:  # noqa: SIM105 - inline try/except is clearer than contextlib.suppress for a single-line value assignment
            embed.timestamp = datetime.fromisoformat(timestamp)
        except ValueError:
            pass
    return embed


def parse_jump_url(url: str) -> tuple[int, int, int] | None:
    """extract (guild_id, channel_id, message_id) from a discord jump url, or None."""
    m = _JUMP_URL_RE.match(url)
    if m:
        return int(m.group(1)), int(m.group(2)), int(m.group(3))
    return None


def _attachment_kind(attachment: dict) -> str:
    mime = (attachment.get('content_type') or '').lower()
    if not mime or mime == 'application/octet-stream':
        name = attachment.get('filename') or ''
        url = _strip_query(attachment.get('url') or '')
        mime = mimetypes.guess_file_type(name)[0] or mimetypes.guess_file_type(url)[0] or ''
        if not mime and _looks_like_image_url(url):
            return 'image'
    return mime.partition('/')[0]


def _attachment_caption(attachments: list[dict]) -> str:
    kinds = {_attachment_kind(item) for item in attachments}
    kind = kinds.pop() if len(kinds) == 1 else 'file'
    single, plural = {
        'image': ('an image', 'images'),
        'video': ('a video', 'videos'),
        'audio': ('an audio file', 'audio files'),
    }.get(kind, ('a file', 'files'))
    count = len(attachments)
    return f'*sent {single}*' if count == 1 else f'*sent {count} {plural}*'


def _is_image(attachment: dict) -> bool:
    return bool(attachment.get('url')) and _attachment_kind(attachment) == 'image'
