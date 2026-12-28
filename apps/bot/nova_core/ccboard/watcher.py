# SPDX-License-Identifier: Apache-2.0
"""nova_core.ccboard.watcher | reaction event handlers for the ccboard system."""

import re
import time

import discord
import structlog

from attu_models import MessageDocument
from nova_core import ccboard
from nova_core.ccboard.documents import BoardEntryDocument, ReactionDocument
from nova_core.client import intake, retention
from nova_core.client.core import config
from nova_core.config import GuildCCBoard
from nova_core.starboard.repositories import StarboardRepository


logger = structlog.stdlib.get_logger(__name__)


# --- repo access ---


def _get_reaction_repo():
    if ccboard._reaction_repo is None:
        raise RuntimeError('ccboard reaction repo not initialized')
    return ccboard._reaction_repo


def _get_entry_repo():
    if ccboard._entry_repo is None:
        raise RuntimeError('ccboard entry repo not initialized')
    return ccboard._entry_repo


def _get_message_repo():
    # imported here so ccboard.watcher can be imported before nova_core.client.messages
    # finishes wiring its module-level singleton during startup
    from nova_core.client.messages import _get_repo as _msg_repo

    return _msg_repo()


# --- discord helpers ---


async def _fetch_message_from_discord(message_id: int, channel_id: int, guild_id: int) -> MessageDocument | None:
    """fetch a discord message and convert to MessageDocument; None on any failure."""
    from nova_core.client.core import bot

    try:
        channel = bot.get_channel(channel_id)
        if channel is None:
            channel = await bot.fetch_channel(channel_id)
    except (discord.NotFound, discord.Forbidden, discord.HTTPException) as err:
        logger.debug(f'ccboard: channel {channel_id} unavailable: {err}')
        return None
    if not isinstance(channel, discord.abc.Messageable) or not intake.allows_channel(guild_id, channel):
        return None

    try:
        msg = await channel.fetch_message(message_id)
    except (discord.NotFound, discord.Forbidden, discord.HTTPException) as err:
        logger.debug(f'ccboard: discord fetch failed for {message_id}: {err}')
        return None

    from nova_core.client.messages import build_message_doc

    if not intake.allows_message(guild_id, msg):
        return None
    return await build_message_doc(msg, archive_files=False)


async def _resolve_snapshot(message_id: int, channel_id: int, guild_id: int) -> MessageDocument | None:
    """try the messages collection first, then fall back to a discord fetch."""
    msg_repo = _get_message_repo()
    doc = await msg_repo.get(message_id)
    if doc is not None:
        return doc if doc.channel_id == channel_id and intake.allows_snapshot(guild_id, doc) else None
    return await _fetch_message_from_discord(message_id, channel_id, guild_id)


async def _resolve_reply_snapshot(snapshot: MessageDocument, guild_id: int) -> MessageDocument | None:
    """fetch the reply target's MessageDocument when snapshot.refs.reply_to is set."""
    if snapshot.content.forwarded or snapshot.refs.reply_to is None:
        return None
    msg_repo = _get_message_repo()
    doc = await msg_repo.get(snapshot.refs.reply_to)
    if doc is not None:
        return doc if intake.allows_snapshot(guild_id, doc) else None
    return await _fetch_message_from_discord(snapshot.refs.reply_to, snapshot.channel_id, guild_id)


async def _legacy_display_source(reply: MessageDocument, legacy: StarboardRepository) -> int | None:
    """older /stars results can lack refs.starboard_post. verify the bot and the linked record."""
    from nova_core.client.core import bot
    from nova_core.starboard.handlers import parse_jump_url, parse_starboard_content

    if not bot.user or reply.author.id != bot.user.id:
        return None
    counts, url = parse_starboard_content(reply.content.text)
    target = parse_jump_url(url) if counts and url and reply.content.text.endswith(f' | {url}') else None
    if not target or target[0] != reply.guild_id:
        return None
    record = await legacy.get(target[2])
    if record and (record.guild_id, record.channel_id, record.message_id) == target:
        return record.message_id
    return None


async def board_reply_context(snapshot: MessageDocument, reply: MessageDocument | None, *, legacy: StarboardRepository | None = None) -> MessageDocument | None:
    """quote the original behind a board post or /stars display without changing vote attribution."""
    if snapshot.content.forwarded or not snapshot.refs.reply_to or (reply and reply.guild_id != snapshot.guild_id):
        return None
    if reply and (not reply.author.bot or reply.content.forwarded):
        return reply

    target = snapshot.refs.reply_to
    original_id = reply.refs.starboard_post if reply else None
    if not original_id and legacy is not None:
        record = await legacy.get_by_starboard_message(target)
        if record and record.guild_id == snapshot.guild_id:
            original_id = record.message_id
        elif reply:
            original_id = await _legacy_display_source(reply, legacy)

    entries = _get_entry_repo()
    if original_id:
        if original_id in (snapshot.message_id, target):
            return reply
        original = await _get_message_repo().get(original_id)
        if original and original.guild_id == snapshot.guild_id:
            return original
        entry = await entries.get(original_id)
    else:
        entry = await entries.get_by_starboard_message(target) or await entries.get_by_display_message(target)
    if entry and entry.guild_id == snapshot.guild_id and entry.snapshot.guild_id == snapshot.guild_id and entry.message_id not in (snapshot.message_id, target):
        return entry.snapshot
    return reply


async def _remove_reaction_from_discord(channel_id: int, message_id: int, user_id: int, emoji_str: str) -> bool:
    """remove a reaction from discord. caller must register the pending key first.
    returns True on success; on failure the pending key is discarded by the caller's
    helper (see _safe_remove_reaction)."""
    from nova_core.client.core import bot

    try:
        channel = bot.get_channel(channel_id)
        if channel is None:
            channel = await bot.fetch_channel(channel_id)
        message = channel.get_partial_message(message_id)  # type: ignore[union-attr]
        await message.remove_reaction(emoji_str, discord.Object(id=user_id))
        return True
    except Exception as err:
        logger.debug(f'ccboard: could not remove {emoji_str} from {user_id} on {message_id}: {err}')
        return False


async def _safe_remove_reaction(channel_id: int, message_id: int, user_id: int, emoji_str: str) -> bool:
    """register pending key, attempt removal, discard the key on failure.
    returns True if discord accepted the removal."""
    ccboard.register_pending_removal(channel_id, message_id, user_id, emoji_str)
    ok = await _remove_reaction_from_discord(channel_id, message_id, user_id, emoji_str)
    if not ok:
        ccboard.discard_pending_removal(channel_id, message_id, user_id, emoji_str)
    return ok


# --- redirect ---


def board_header_target(content: str, guild_id: int, author_id: int, bot_id: int | None) -> tuple[int, int] | None:
    """recognize our own score headers even after a display drops out of the redirect list."""
    if not bot_id or author_id != bot_id:
        return None
    prefix, _, link = content.rpartition(' | ')
    match = re.fullmatch(rf'https://discord\.com/channels/{guild_id}/([0-9]{{1,20}})/([0-9]{{1,20}})', link)
    if not match:
        return None
    if not re.fullmatch(r'(?:\*\*)?-?\d+ .+|.+ \*\*\d+\*\*', prefix):
        return None
    return int(match[1]), int(match[2])


async def is_board_output(guild_id: int, message_id: int, author_id: int, content: str) -> bool:
    """exclude board copies and command displays from independent discovery and publication."""
    entries = _get_entry_repo()
    owner = await entries.get_by_starboard_message(message_id) or await entries.get_by_display_message(message_id)
    if owner and owner.guild_id == guild_id:
        return True
    return _own_board_header(guild_id, author_id, content)


def _own_board_header(guild_id: int, author_id: int, content: str) -> bool:
    from nova_core.client.core import bot

    return board_header_target(content, guild_id, author_id, bot.user.id if bot.user else None) is not None


async def _resolve_redirect(guild_id: int, channel_id: int, message_id: int, ccboard_channel_id: int) -> tuple[int, int] | None:
    """follow stored copies to their original, rejecting cycles and cross-guild links."""
    entries = _get_entry_repo()
    seen = set()
    while message_id not in seen:
        seen.add(message_id)
        owner = await entries.get_by_starboard_message(message_id) if channel_id == ccboard_channel_id else None
        if owner is None:
            owner = await entries.get_by_display_message(message_id)
        if owner is None:
            return message_id, channel_id
        if owner.guild_id != guild_id:
            return None
        message_id, channel_id = owner.message_id, owner.channel_id
        if not owner.snapshot.author.bot:
            return message_id, channel_id
    logger.warning(f'[{guild_id}] circular ccboard redirect for message {message_id}')
    return None


# --- backfill ---


async def _backfill_existing_reactions(
    *,
    real_message_id: int,
    real_channel_id: int,
    guild_id: int,
    snapshot: MessageDocument,
    effective_author_id: int | None,
    cfg,
    skip_user: int,
    skip_emoji: str,
    now: int,
) -> None:
    """walk the discord message's existing reactions and import them as ReactionDocuments.

    skips (skip_user, skip_emoji) since the caller is mid-handle for that pair.
    bot reactors are filtered. self-stars (reactor == effective author) are filtered.
    one-vote enforcement is applied per-user across emojis.
    """
    from nova_core.client.core import bot

    try:
        channel = bot.get_channel(real_channel_id)
        if channel is None:
            channel = await bot.fetch_channel(real_channel_id)
        if not isinstance(channel, discord.abc.Messageable):
            return
        discord_msg = await channel.fetch_message(real_message_id)
    except Exception as err:
        logger.debug(f'ccboard: backfill fetch failed for {real_message_id}: {err}')
        return

    reaction_repo = _get_reaction_repo()
    credited_author_id = effective_author_id if effective_author_id is not None else snapshot.author.id

    from nova_core.ccboard.auditor import collect_live_reactions

    rows, _ = await collect_live_reactions(discord_msg, configured_emojis=set(cfg.emojis))
    seen_users: set[int] = set()
    for row in rows:
        if row.is_bot_reactor or cfg.primary_account(row.user_id) == cfg.primary_account(credited_author_id) or row.user_id in seen_users:
            continue
        if row.user_id == skip_user and row.emoji_str == skip_emoji:
            continue
        seen_users.add(row.user_id)
        await reaction_repo.upsert_active(
            ReactionDocument(
                message_id=real_message_id,
                user_id=row.user_id,
                guild_id=guild_id,
                author_id=snapshot.author.id,
                emoji_str=row.emoji_str,
                is_super=row.is_super,
                point_value=cfg.reaction_points(row.emoji_str, is_super=row.is_super),
                reacted_at=now,
                removed=False,
                removed_at=None,
                source_message_id=real_message_id,
                source_channel_id=real_channel_id,
            )
        )
    backfilled = len(seen_users)
    if backfilled:
        logger.info(f'ccboard: backfilled {backfilled} existing reaction(s) on message {real_message_id}')


async def prepare_entry(real_message_id: int, real_channel_id: int, guild_id: int, cfg: GuildCCBoard, now: int) -> BoardEntryDocument | None:
    """prepare the same snapshot for discovery and find without importing votes twice."""
    if cfg.is_excluded(real_message_id) or not intake.public_source(guild_id, real_channel_id):
        return None
    snapshot = await _resolve_snapshot(real_message_id, real_channel_id, guild_id)
    if snapshot is None:
        logger.debug(f'ccboard: cannot snapshot {real_message_id}; skipping')
        return None

    if snapshot.author.bot and (snapshot.refs.starboard_post or _own_board_header(guild_id, snapshot.author.id, snapshot.content.text)):
        return None

    standalone = snapshot.author.bot and str(real_message_id) in cfg.standalone_bot_posts
    reply_snapshot = None if standalone else await _resolve_reply_snapshot(snapshot, guild_id)

    # attribution: bot-authored replies credit the reply target's author
    effective_author_id: int | None = None
    if snapshot.author.bot and reply_snapshot is not None:
        effective_author_id = reply_snapshot.author.id

    entry = BoardEntryDocument(
        message_id=real_message_id,
        channel_id=real_channel_id,
        guild_id=guild_id,
        author_id=snapshot.author.id,
        effective_author_id=effective_author_id,
        starboard_message_id=None,
        display_message_ids=[],
        net_points=0,
        positive_points=0,
        last_reaction_at=now,
        last_synced_at=0,
        is_dirty=True,
        reply_created=False,
        snapshot=snapshot,
        reply_snapshot=None if standalone else await board_reply_context(snapshot, reply_snapshot),
    )
    if not intake.allows_entry(guild_id, entry) or not await retention.allow_entry(entry):
        return None
    return entry


async def _ensure_entry(
    *,
    real_message_id: int,
    real_channel_id: int,
    guild_id: int,
    cfg,
    skip_user: int,
    skip_emoji: str,
    now: int,
) -> BoardEntryDocument | None:
    """return the existing entry or create one by snapshotting the message.

    on first creation, walks discord's reactions and imports them via _backfill_existing_reactions.
    returns None if the snapshot cannot be resolved (deleted message with no db record).
    """
    if cfg.is_excluded(real_message_id) or not intake.public_source(guild_id, real_channel_id):
        return None

    entry_repo = _get_entry_repo()
    existing = await entry_repo.get(real_message_id)
    if existing is not None:
        return existing if intake.allows_entry(guild_id, existing) else None

    entry = await prepare_entry(real_message_id, real_channel_id, guild_id, cfg, now)
    if entry is None:
        return None
    snapshot = entry.snapshot
    effective_author_id = entry.effective_author_id
    await entry_repo.upsert(entry)

    await _backfill_existing_reactions(
        real_message_id=real_message_id,
        real_channel_id=real_channel_id,
        guild_id=guild_id,
        snapshot=snapshot,
        effective_author_id=effective_author_id,
        cfg=cfg,
        skip_user=skip_user,
        skip_emoji=skip_emoji,
        now=now,
    )

    return entry


# --- recompute ---


async def _recompute_and_mark(message_id: int, *, now: int, cfg: GuildCCBoard) -> None:
    """re-aggregate points from active reactions and flag the entry for the manager."""
    reaction_repo = _get_reaction_repo()
    entry_repo = _get_entry_repo()
    if cfg.account_links:
        entry = await entry_repo.get(message_id)
        if entry is None:
            return
        net, positive = await reaction_repo.linked_points(entry, cfg)
    else:
        net, positive = await reaction_repo.aggregate_points(message_id)
    await entry_repo.set_points(message_id, net_points=net, positive_points=positive, linked_score=bool(cfg.account_links))
    await entry_repo.mark_dirty(message_id, last_reaction_at=now)


# --- public handlers ---


async def handle_reaction_add(  # noqa: PLR0911 - early returns mirror the 10-step spec flow; collapsing them obscures the gating order
    guild_id: int,
    channel_id: int,
    message_id: int,
    user_id: int,
    emoji_str: str,
    is_burst: bool,
    is_bot: bool,
) -> None:
    """process a raw_reaction_add event for a configured ccboard emoji.

    follows the 10-step flow: redirect resolution, snapshot backfill, self-star
    auto-remove, one-vote enforcement, upsert, recompute.
    """
    try:
        guild_cfg = config.guild(guild_id)
    except Exception:
        return
    cfg = guild_cfg.ccboard
    if not cfg.enabled:
        return
    if emoji_str not in cfg.emojis:
        return
    if is_bot:
        return

    # step 4 - redirect to the original message; preserve physical location
    target = await _resolve_redirect(guild_id, channel_id, message_id, cfg.channel_id)
    if target is None:
        return
    real_message_id, real_channel_id = target
    source_message_id, source_channel_id = message_id, channel_id

    # step 5 - acquire the per-message lock keyed on the resolved message id
    lock = ccboard.get_lock(real_message_id)
    async with lock:
        now = int(time.time())

        # step 6 - backfill: ensure the entry exists, snapshot the message if first-touch
        entry = await _ensure_entry(
            real_message_id=real_message_id,
            real_channel_id=real_channel_id,
            guild_id=guild_id,
            cfg=cfg,
            skip_user=user_id,
            skip_emoji=emoji_str,
            now=now,
        )
        if entry is None:
            return

        credited_author_id = entry.effective_author_id if entry.effective_author_id is not None else entry.snapshot.author.id

        # step 7 - self-star: register pending key on the *physical* location, remove, return
        if cfg.primary_account(user_id) == cfg.primary_account(credited_author_id):
            await _safe_remove_reaction(source_channel_id, source_message_id, user_id, emoji_str)
            return

        reaction_repo = _get_reaction_repo()
        existing = await reaction_repo.get_active(real_message_id, user_id)
        point_value = cfg.reaction_points(emoji_str, is_super=is_burst)

        # step 8 - one-vote enforcement
        if existing is not None and existing.emoji_str == emoji_str:
            # same-emoji re-react: refresh in place. discord already enforces one
            # reaction-per-emoji-per-user so no removal is needed. point_value is
            # re-snapshotted from current cfg (may differ from existing.point_value
            # if cfg.emojis weights changed since last reaction); stamp
            # last_recounted_at so the auditor's recount staleness predicate sees
            # this record as fresh.
            refreshed = ReactionDocument(
                message_id=real_message_id,
                user_id=user_id,
                guild_id=guild_id,
                author_id=entry.author_id,
                emoji_str=emoji_str,
                is_super=is_burst,
                point_value=point_value,
                reacted_at=now,
                removed=False,
                removed_at=None,
                source_message_id=source_message_id,
                source_channel_id=source_channel_id,
                last_recounted_at=now,
            )
            await reaction_repo.upsert_active(refreshed)
            await _recompute_and_mark(real_message_id, now=now, cfg=cfg)
            return

        if existing is not None and existing.emoji_str != emoji_str:
            # different-emoji vote change: remove the OLD reaction from its physical location.
            # db correctness wins over discord visual consistency - on api failure we still
            # soft-delete the old doc and proceed.
            await _safe_remove_reaction(
                existing.source_channel_id,
                existing.source_message_id,
                user_id,
                existing.emoji_str,
            )
            await reaction_repo.soft_delete(real_message_id, user_id, expected_emoji=existing.emoji_str, now=now)

        # step 9 - upsert the new ReactionDocument
        new_doc = ReactionDocument(
            message_id=real_message_id,
            user_id=user_id,
            guild_id=guild_id,
            author_id=entry.author_id,
            emoji_str=emoji_str,
            is_super=is_burst,
            point_value=point_value,
            reacted_at=now,
            removed=False,
            removed_at=None,
            source_message_id=source_message_id,
            source_channel_id=source_channel_id,
        )
        await reaction_repo.upsert_active(new_doc)

        # step 10 - recompute and mark dirty so the manager picks it up
        await _recompute_and_mark(real_message_id, now=now, cfg=cfg)


async def handle_reaction_remove(  # noqa: PLR0911 - early returns mirror the 4-step spec flow; collapsing them hides the pending-key short-circuit
    guild_id: int,
    channel_id: int,
    message_id: int,
    user_id: int,
    emoji_str: str,
) -> None:
    """process a raw_reaction_remove event for a configured ccboard emoji."""
    try:
        guild_cfg = config.guild(guild_id)
    except Exception:
        return
    cfg = guild_cfg.ccboard
    if not cfg.enabled:
        return
    if emoji_str not in cfg.emojis:
        return

    # step 1 - consume any pending bot-initiated removal echo for this physical location
    if ccboard.consume_pending_removal(channel_id, message_id, user_id, emoji_str):
        return

    # step 2 - redirect to the original message
    target = await _resolve_redirect(guild_id, channel_id, message_id, cfg.channel_id)
    if target is None:
        return
    real_message_id, _ = target

    # step 3 - lock on the resolved message
    lock = ccboard.get_lock(real_message_id)
    async with lock:
        now = int(time.time())
        reaction_repo = _get_reaction_repo()

        # step 4 - find the active reaction; reject stale echoes via expected_emoji
        existing = await reaction_repo.get_active(real_message_id, user_id)
        if existing is None:
            return
        if existing.emoji_str != emoji_str or existing.source_message_id != message_id:
            # another emoji or physical copy now owns this vote
            return

        deleted = await reaction_repo.soft_delete(real_message_id, user_id, expected_emoji=emoji_str, now=now)
        if deleted is None:
            return
        await _recompute_and_mark(real_message_id, now=now, cfg=cfg)


async def handle_reaction_clear(guild_id: int, channel_id: int, message_id: int) -> None:
    """process a raw_reaction_clear event - all emojis cleared on a message."""
    try:
        guild_cfg = config.guild(guild_id)
    except Exception:
        return
    cfg = guild_cfg.ccboard
    if not cfg.enabled:
        return

    target = await _resolve_redirect(guild_id, channel_id, message_id, cfg.channel_id)
    if target is None:
        return
    real_message_id, _ = target

    lock = ccboard.get_lock(real_message_id)
    async with lock:
        now = int(time.time())
        reaction_repo = _get_reaction_repo()
        affected = await reaction_repo.soft_delete_all_for_message(real_message_id, source_message_id=message_id, now=now)
        if affected == 0:
            return
        await _recompute_and_mark(real_message_id, now=now, cfg=cfg)


async def handle_reaction_clear_emoji(guild_id: int, channel_id: int, message_id: int, emoji_str: str) -> None:
    """process a raw_reaction_clear_emoji event - one emoji cleared on a message."""
    try:
        guild_cfg = config.guild(guild_id)
    except Exception:
        return
    cfg = guild_cfg.ccboard
    if not cfg.enabled:
        return
    if emoji_str not in cfg.emojis:
        return

    target = await _resolve_redirect(guild_id, channel_id, message_id, cfg.channel_id)
    if target is None:
        return
    real_message_id, _ = target

    lock = ccboard.get_lock(real_message_id)
    async with lock:
        now = int(time.time())
        reaction_repo = _get_reaction_repo()
        affected = await reaction_repo.soft_delete_all_for_message(real_message_id, source_message_id=message_id, emoji_str=emoji_str, now=now)
        if affected == 0:
            return
        await _recompute_and_mark(real_message_id, now=now, cfg=cfg)


logger.info('registered: ccboard watcher')
