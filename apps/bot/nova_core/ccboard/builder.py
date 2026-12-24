# SPDX-License-Identifier: Apache-2.0
"""nova_core.ccboard.builder | rule-pipeline embed builder for ccboard posts."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

import discord
import structlog

from attu_models import MessageDocument
from nova_core.ccboard.documents import BoardEntryDocument
from nova_core.client.util import format_message_link
from nova_core.config import GuildCCBoard
from nova_core.starboard.handlers import (
    _hydrate_stored_embed,
    _is_image,
    _parse_color,
    _should_merge_stored_embed,
)


logger = structlog.stdlib.get_logger(__name__)


# color used for the "replying to" reply-context embed (discord dark background)
_REPLY_COLOR = 0x2B2D31

_GENAI_AUTHOR_ID = 974297735559806986
_GENAI_PROMO = 'You can get premium perks for your server by purchasing GenAi Premium. More about premium `/boost info`'

# tenor / giphy / etc. patterns where discord rewrites .gif into a .png proxy preview
_GIF_HOST_HINTS = ('tenor.com', 'giphy.com', 'gfycat.com', 'klipy.com')


# --- pipeline state ---


@dataclass
class _State:
    """mutable state passed between pipeline rules."""

    main_embed: discord.Embed
    extra_embeds: list[discord.Embed] = field(default_factory=list)
    reply_embed: discord.Embed | None = None
    jump_url: str = ''
    color: int = 0
    image_attachments: list[dict] = field(default_factory=list)
    gif_uploaded: bool = False


# --- helpers ---


def format_board_user(user_id: int, display_names: dict[str, str] | None) -> str:
    """render a configured name as plain text in a leaderboard or streak description."""
    name = display_names.get(str(user_id)) if display_names else None
    if name is None:
        return f'<@{user_id}>'
    return discord.utils.escape_mentions(discord.utils.escape_markdown(name, ignore_links=False))


def build_content(entry: BoardEntryDocument, config: GuildCCBoard) -> str:
    """bold the score and its label while keeping the message link separate."""
    jump_url = format_message_link(entry.guild_id, entry.channel_id, entry.message_id)
    return f'**{entry.net_points} {config.points_label}** | {jump_url}'


def _jump_url(snapshot: MessageDocument) -> str:
    return format_message_link(snapshot.guild_id, snapshot.channel_id, snapshot.message_id)


def _display_text(snapshot: MessageDocument) -> str:
    """omit the GenAi promotion only when it occupies a whole line."""
    text = snapshot.content.text
    if snapshot.author.id != _GENAI_AUTHOR_ID or _GENAI_PROMO not in text:
        return text
    lines = text.splitlines()
    if _GENAI_PROMO not in lines:
        return text
    return '\n'.join(line for line in lines if line != _GENAI_PROMO).strip('\n')


def _is_voice_attachment(attachment: dict) -> bool:
    """detect a discord voice memo attachment by content type."""
    ct = attachment.get('content_type', '')
    return ct.startswith('audio/')


def _is_gif_url(url: str | None) -> bool:
    return (url or '').partition('?')[0].lower().endswith('.gif')


def _looks_like_gif_embed(stored: dict) -> bool:
    """recognize GIF previews even when Discord supplies a video and a still."""
    url = (stored.get('url') or '').lower()
    if any(host in url for host in _GIF_HOST_HINTS):
        return True
    return any((stored.get(key) or '').partition('?')[0].lower().endswith(('.gif', '.gifv')) for key in ('image_url', 'video_url'))


def _resolve_gif_url(stored: dict) -> str | None:
    """only image formats can render in an embed image slot."""
    video = stored.get('video_url')
    if _is_gif_url(video):
        return video
    return stored.get('image_url') or stored.get('thumbnail_url')


def video_preview(entry: BoardEntryDocument) -> dict | None:
    """select a standalone animation link, including snapshots taken before Discord unfurled it."""
    content = entry.snapshot.content
    link = _display_text(entry.snapshot).strip()
    if content.attachments or not link.startswith(('https://tenor.com/view/', 'https://klipy.com/gifs/')) or len(link.split()) != 1:
        return None
    stored = next((item for item in content.embeds if item.get('url') == link), {'url': link})
    if _is_gif_url(_resolve_gif_url(stored)):
        return None
    return stored


# --- rules ---


def rule_base(entry: BoardEntryDocument, config: GuildCCBoard, state: _State) -> _State:
    """seed the main embed with author, timestamp, jump url, and color."""
    snapshot = entry.snapshot
    state.jump_url = _jump_url(snapshot)
    color_hex = config.positive_color if entry.net_points > 0 else config.negative_color
    state.color = _parse_color(color_hex)

    main = discord.Embed(color=state.color)
    name = config.display_names.get(str(snapshot.author.id), snapshot.author.name)
    main.set_author(name=name, url=state.jump_url)
    main.timestamp = datetime.fromtimestamp(snapshot.created_at, tz=UTC)
    state.main_embed = main
    return state


def _ensure_description(embed: discord.Embed, *, has_media: bool = False) -> None:
    if not (embed.description or '').strip():
        embed.description = '*no content*' if embed.image or has_media else '*idk, see original message*'


def _winning_answer(fields: dict) -> str:
    emoji = fields.get('victor_answer_emoji_name') or ''
    emoji_id = fields.get('victor_answer_emoji_id')
    if emoji and emoji_id:
        emoji = f'<:{emoji}:{emoji_id}>'
    text = fields.get('victor_answer_text') or ''
    return f'{emoji} {discord.utils.escape_markdown(text, as_needed=True)}'.strip()


def _poll_stats(fields: dict) -> str:
    try:
        votes = int(fields['victor_answer_votes'])
        total = int(fields['total_votes'])
    except (ValueError, TypeError):
        return ''
    if total <= 0 or not 0 <= votes <= total:
        return ''
    percent = f'{votes * 100 / total:.1f}'.removesuffix('.0')
    unit = 'vote' if total == 1 else 'votes'
    return f'\n*{percent}% · {votes} of {total} {unit}*'


def _render_poll_result(stored: dict, embed: discord.Embed, quote: discord.Embed | None = None) -> bool:
    """recognize the field signature because stored snapshots omit Discord's embed type."""
    if stored.get('type', 'poll_result') != 'poll_result':
        return False
    fields = {field.get('name'): field.get('value') for field in stored.get('fields') or []}
    question = fields.get('poll_question_text')
    if not question or 'victor_answer_votes' not in fields or 'total_votes' not in fields:
        return False

    heading = f'📊 {question}'
    prefix = ''
    if quote and (quote.description or '').startswith(heading) and len(heading) <= 256:
        quote.title = heading
        quote.description = quote.description.removeprefix(heading).lstrip() or None
    else:
        prefix = f'**{discord.utils.escape_markdown(question, as_needed=True)}**\n'

    winner = _winning_answer(fields)
    embed.title = 'Winning answer' if winner else 'Poll closed'
    embed.description = prefix + (winner + _poll_stats(fields) if winner else '*No winning answer reported*')
    return True


def rule_reply_context(entry: BoardEntryDocument, config: GuildCCBoard, state: _State) -> _State:
    """prepend a quoted-reply embed when the snapshot was a reply"""
    ref_doc = entry.reply_snapshot
    if entry.snapshot.content.forwarded or ref_doc is None:
        return state

    reply = discord.Embed(color=_REPLY_COLOR)
    name = config.display_names.get(str(ref_doc.author.id), ref_doc.author.name)
    reply.set_author(name=f'replying to {name}', url=_jump_url(ref_doc))
    content = ref_doc.content
    first = content.embeds[0] if content.embeds else {}
    reply.description = _display_text(ref_doc) or content.poll_text
    if not reply.description and not _render_poll_result(first, reply):
        reply.description = first.get('title') or first.get('description')
    image = next((item for item in content.attachments if _is_image(item)), None)
    if image:
        reply.set_image(url=image['url'])
    _ensure_description(reply)

    state.reply_embed = reply
    return state


def rule_text_content(entry: BoardEntryDocument, config: GuildCCBoard, state: _State) -> _State:
    """copy the snapshot text into the main embed description."""
    text = _display_text(entry.snapshot)
    if text and text.strip():
        state.main_embed.description = text
    elif entry.snapshot.content.poll_text:
        state.main_embed.description = entry.snapshot.content.poll_text
    return state


def rule_primary_image(entry: BoardEntryDocument, config: GuildCCBoard, state: _State) -> _State:
    """attach the first image attachment to the main embed.

    sets `main_embed.url = jump_url` so multi-image galleries render as a single
    connected unit on discord - the legacy starboard skipped this and the gallery
    rendered as disconnected blocks.
    """
    attachments = entry.snapshot.content.attachments
    state.image_attachments = [a for a in attachments if _is_image(a)]
    if not state.image_attachments:
        return state

    first = state.image_attachments[0]
    state.main_embed.set_image(url=first['url'])
    # gallery url-share fix: every embed in a multi-image gallery must share the same url
    state.main_embed.url = state.jump_url
    return state


def rule_extra_images(entry: BoardEntryDocument, config: GuildCCBoard, state: _State) -> _State:
    """promote any additional image attachments into extra embeds.

    each extra embed must share `state.jump_url` so discord groups them into the
    same gallery as the main embed.
    """
    if len(state.image_attachments) <= 1:
        return state
    for att in state.image_attachments[1:]:
        extra = discord.Embed(color=state.color, url=state.jump_url)
        extra.set_image(url=att['url'])
        state.extra_embeds.append(extra)
    return state


def _has_preview_content(stored: dict) -> bool:
    """discord rejects an embed containing only metadata such as a url or color."""
    keys = ('title', 'description', 'author_name', 'footer_text', 'image_url', 'video_url', 'thumbnail_url')
    return bool(stored.get('fields')) or any((stored.get(key) or '').strip() for key in keys)


def rule_link_previews(entry: BoardEntryDocument, config: GuildCCBoard, state: _State) -> _State:
    """hydrate stored embed metadata.

    simple previews (description-only or image-only) merge into the main embed;
    richer ones (with title, fields, author, footer) become extra embeds.
    """
    stored_list = entry.snapshot.content.embeds
    if not stored_list:
        return state

    has_attachment_image = bool(state.image_attachments)
    main_text = state.main_embed.description
    main_has_image = bool(state.main_embed.image and state.main_embed.image.url)

    for stored in stored_list:
        if not main_text and _render_poll_result(stored, state.main_embed, state.reply_embed):
            main_text = state.main_embed.description
            continue
        # gif previews are handled in rule_gif so they pick up the gif url, not the png proxy
        if _looks_like_gif_embed(stored) or not _has_preview_content(stored):
            continue
        if not main_text and not main_has_image and _should_merge_stored_embed(stored):
            # description-only merges land on the main embed
            if stored.get('description') and not state.main_embed.description:
                state.main_embed.description = stored['description']
                main_text = state.main_embed.description
            stored_image = stored.get('image_url') or stored.get('video_url') or stored.get('thumbnail_url')
            if stored_image and not has_attachment_image and not main_has_image:
                state.main_embed.set_image(url=stored_image)
                main_has_image = True
        else:
            state.extra_embeds.append(_hydrate_stored_embed(stored))
    return state


def rule_sticker(entry: BoardEntryDocument, config: GuildCCBoard, state: _State) -> _State:
    """surface sticker-only messages using the cdn url as the image."""
    content = entry.snapshot.content
    if not content.sticker_urls:
        return state
    # only fire when there's no other media - text + sticker keeps the text
    if state.image_attachments or content.embeds:
        return state
    if not state.main_embed.image or not state.main_embed.image.url:
        state.main_embed.set_image(url=content.sticker_urls[0])
    if not _display_text(entry.snapshot) and not state.main_embed.description:
        state.main_embed.description = '*sticker*'
    return state


def rule_voice_memo(entry: BoardEntryDocument, config: GuildCCBoard, state: _State) -> _State:
    """recognize voice memos and replace the empty preview with a notice."""
    attachments = entry.snapshot.content.attachments
    if not attachments:
        return state
    # voice memos arrive as a single audio attachment with no other media
    if len(attachments) != 1 or not _is_voice_attachment(attachments[0]):
        return state
    if state.image_attachments or _display_text(entry.snapshot):
        return state
    state.main_embed.description = 'voice memo - playback unavailable'
    # voice memo has no useful image; clear any stale gallery state
    state.main_embed.set_image(url=None)
    state.main_embed.url = None
    return state


def rule_gif(entry: BoardEntryDocument, config: GuildCCBoard, state: _State) -> _State:
    """show a GIF or still preview unless the video is already attached."""
    if state.gif_uploaded:
        return state
    stored_list = entry.snapshot.content.embeds
    for stored in stored_list:
        if not _looks_like_gif_embed(stored):
            continue
        gif_url = _resolve_gif_url(stored)
        if gif_url and (not state.main_embed.image or not state.main_embed.image.url):
            state.main_embed.set_image(url=gif_url)
            # share the jump url so any extra image embeds group into the same gallery
            state.main_embed.url = state.jump_url
            # one gif is enough; skip remaining gif embeds to avoid stacking previews
            break
    return state


def rule_forwarded(entry: BoardEntryDocument, config: GuildCCBoard, state: _State) -> _State:
    """tag forwarded messages with a footer marker."""
    if entry.snapshot.content.forwarded:
        state.main_embed.set_footer(text='forwarded message')
    return state


# --- pipeline ---


_RULE = Callable[[BoardEntryDocument, GuildCCBoard, _State], _State]

_PIPELINE: tuple[_RULE, ...] = (
    rule_base,
    rule_reply_context,
    rule_text_content,
    rule_primary_image,
    rule_extra_images,
    rule_link_previews,
    rule_sticker,
    rule_voice_memo,
    rule_gif,
    rule_forwarded,
)


def build_embeds(entry: BoardEntryDocument, config: GuildCCBoard, *, has_files: bool = False, gif_uploaded: bool = False) -> list[discord.Embed]:
    """run the rule pipeline and return the full embed list for one ccboard entry.

    rules are pure: each takes (entry, config, state) and returns the updated state.
    the final list is `[reply_embed?, main_embed, *extra_embeds]`. all embeds in a
    multi-image gallery share `main_embed.url == jump_url` so discord groups them
    visually - this is the regression fix versus the legacy starboard.
    """
    state = _State(main_embed=discord.Embed(), gif_uploaded=gif_uploaded)
    for rule in _PIPELINE:
        state = rule(entry, config, state)
    _ensure_description(state.main_embed, has_media=has_files or bool(state.extra_embeds))
    out: list[discord.Embed] = []
    if state.reply_embed is not None:
        out.append(state.reply_embed)
    out.append(state.main_embed)
    out.extend(state.extra_embeds)
    return out


logger.info('registered: ccboard builder')
