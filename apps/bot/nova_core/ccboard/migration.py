# SPDX-License-Identifier: Apache-2.0
"""nova_core.ccboard.migration | one-shot starboard -> ccboard data migration."""

import time

import discord
import structlog

from attu_models import (
    MessageAuthor,
    MessageContent,
    MessageDocument,
    MessageRefs,
)
from nova_core.ccboard import get_lock
from nova_core.ccboard.documents import BoardEntryDocument, ReactionDocument
from nova_core.client.core import bot, config
from nova_core.client.messages import _get_repo as _get_message_repo
from nova_core.config import GuildCCBoard, GuildConfig
from nova_core.starboard.documents import StarredMessageDocument
from nova_core.starboard.handlers import _get_repo as _get_starboard_repo


logger = structlog.stdlib.get_logger(__name__)


def _get_reaction_repo():
    from nova_core import ccboard

    if ccboard._reaction_repo is None:
        raise RuntimeError('ccboard reaction repo not initialized')
    return ccboard._reaction_repo


def _get_entry_repo():
    from nova_core import ccboard

    if ccboard._entry_repo is None:
        raise RuntimeError('ccboard entry repo not initialized')
    return ccboard._entry_repo


def _placeholder_message(message_id: int, channel_id: int, guild_id: int, author_id: int) -> MessageDocument:
    """build a minimal MessageDocument when the original is unavailable from db or discord."""
    return MessageDocument(
        message_id=message_id,
        guild_id=guild_id,
        channel_id=channel_id,
        author=MessageAuthor(id=author_id, name=f'user-{author_id}', bot=False),
        content=MessageContent(text=''),
        refs=MessageRefs(),
        created_at=0,
    )


async def _fetch_message_from_discord(message_id: int, channel_id: int, guild_id: int) -> MessageDocument | None:
    """attempt to fetch a message from discord and convert it to a MessageDocument.
    returns None on any failure so the caller can fall back to a placeholder."""
    try:
        channel = bot.get_channel(channel_id)
        if channel is None:
            channel = await bot.fetch_channel(channel_id)
    except (discord.NotFound, discord.Forbidden, discord.HTTPException) as err:
        logger.debug(f'convert: channel {channel_id} unavailable: {err}')
        return None
    if not isinstance(channel, discord.abc.Messageable):
        return None

    try:
        msg = await channel.fetch_message(message_id)
    except (discord.NotFound, discord.Forbidden, discord.HTTPException) as err:
        logger.debug(f'convert: discord fetch failed for {message_id}: {err}')
        return None

    return MessageDocument(
        message_id=msg.id,
        guild_id=guild_id,
        channel_id=msg.channel.id,
        author=MessageAuthor(id=msg.author.id, name=msg.author.name, bot=msg.author.bot),
        content=MessageContent(text=msg.content or ''),
        refs=MessageRefs(reply_to=msg.reference.message_id if msg.reference else None),
        created_at=int(msg.created_at.timestamp()),
    )


async def _resolve_snapshots(starred: StarredMessageDocument, cfg: GuildCCBoard, *, dry_run: bool, stats: dict[str, int]) -> tuple[MessageDocument, MessageDocument | None]:
    """use the same stored credit evidence in both modes, with Discord fallback only on apply."""
    repo = _get_message_repo()
    standalone = str(starred.message_id) in cfg.standalone_bot_posts
    snapshot = await repo.get(starred.message_id)
    if snapshot is None:
        stats['missing_snapshots'] += 1
        if not dry_run:
            snapshot = await _fetch_message_from_discord(starred.message_id, starred.channel_id, starred.guild_id)
            stats['discord_fetched' if snapshot else 'placeholder'] += 1
        if snapshot is None:
            snapshot = _placeholder_message(starred.message_id, starred.channel_id, starred.guild_id, starred.author_id)
            snapshot.author.bot = standalone

    if snapshot.author.bot and standalone:
        stats['reviewed_standalone_posts'] += 1
        return snapshot, None

    reply_id = snapshot.refs.reply_to
    if reply_id is None or (dry_run and not snapshot.author.bot):
        return snapshot, None

    reply = await repo.get(reply_id)
    if reply is None and not dry_run:
        reply = await _fetch_message_from_discord(reply_id, snapshot.channel_id, starred.guild_id)
    if reply is None and snapshot.author.bot:
        stats['unresolved_bot_replies'] += 1
    return snapshot, reply


async def _build_and_upsert_entry(starred, snapshot: MessageDocument, reply_snapshot: MessageDocument | None, *, effective_author_id: int | None, now: int) -> None:
    """build a BoardEntryDocument from a StarredMessageDocument and upsert; preserves
    last_synced_at, starboard_message_id, and display_message_ids on existing entries
    so re-running the migration is idempotent."""
    entry_repo = _get_entry_repo()
    existing = await entry_repo.get(starred.message_id)
    last_synced_at = existing.last_synced_at if existing else now
    starboard_message_id = existing.starboard_message_id if existing and existing.starboard_message_id else starred.starboard_message_id
    display_message_ids = existing.display_message_ids if existing else []

    entry = BoardEntryDocument(
        message_id=starred.message_id,
        channel_id=starred.channel_id,
        guild_id=starred.guild_id,
        author_id=snapshot.author.id,
        effective_author_id=effective_author_id,
        starboard_message_id=starboard_message_id,
        display_message_ids=display_message_ids,
        net_points=0,
        positive_points=0,
        last_reaction_at=now - 120,
        last_synced_at=last_synced_at,
        is_dirty=False,
        reply_created=starred.reply_created,
        snapshot=snapshot,
        reply_snapshot=reply_snapshot,
    )
    await entry_repo.upsert(entry)


def _votes(starred: StarredMessageDocument, cfg: GuildCCBoard) -> tuple[dict[int, tuple[str, int, bool]], int, int]:
    """mirror the legacy converter's last upsert per voter, with super reactions last."""
    votes = {}
    skipped = collapsed = 0
    for is_super, groups in ((False, starred.reactions), (True, starred.super_reactions)):
        for emoji, users in groups.items():
            if emoji not in cfg.emojis:
                skipped += len(users)
                continue
            points = cfg.reaction_points(emoji, is_super=is_super)
            for user in users:
                if user in votes:
                    collapsed += 1
                votes[user] = (emoji, points, is_super)
    return votes, skipped, collapsed


def _reaction_doc(starred, emoji_str: str, user_id: int, *, author_id: int, weight: int, is_super: bool, now: int) -> ReactionDocument:
    return ReactionDocument(
        message_id=starred.message_id,
        user_id=user_id,
        guild_id=starred.guild_id,
        author_id=author_id,
        emoji_str=emoji_str,
        is_super=is_super,
        point_value=weight,
        reacted_at=now,
        removed=False,
        removed_at=None,
        source_message_id=starred.message_id,
        source_channel_id=starred.channel_id,
    )


def _empty_stats() -> dict[str, int]:
    return {
        'entries_processed': 0,
        'excluded_entries': 0,
        'linked_posts': 0,
        'linked_below_threshold': 0,
        'qualified_by_negative_score': 0,
        'unlinked_above_threshold': 0,
        'collapsed_votes': 0,
        'skipped_self_votes': 0,
        'unresolved_bot_replies': 0,
        'reviewed_standalone_posts': 0,
        'missing_snapshots': 0,
        'reactions_migrated': 0,
        'discord_fetched': 0,
        'placeholder': 0,
        'skipped_unweighted_emojis': 0,
        'skipped_no_config': 0,
    }


def _project_entry(starred: StarredMessageDocument, cfg: GuildCCBoard, stats: dict[str, int], *, credited_author_id: int) -> dict[int, tuple[str, int, bool]]:
    votes, skipped, duplicates = _votes(starred, cfg)
    if votes.pop(credited_author_id, None) is not None:
        stats['skipped_self_votes'] += 1
    stats['reactions_migrated'] += len(votes)
    stats['skipped_unweighted_emojis'] += skipped
    stats['collapsed_votes'] += duplicates
    positive = sum(max(0, points) for _, points, _ in votes.values())
    net = sum(points for _, points, _ in votes.values())
    qualifies = cfg.qualifies_for_post(positive_points=positive, net_points=net)
    stats['qualified_by_negative_score'] += int(qualifies and positive < cfg.threshold)
    if starred.starboard_message_id:
        stats['linked_posts'] += 1
        stats['linked_below_threshold'] += int(not qualifies)
    elif qualifies:
        stats['unlinked_above_threshold'] += 1
    return votes


def _reviewed_entries(rows: list[StarredMessageDocument], cfg: GuildCCBoard) -> list[StarredMessageDocument]:
    """require reviewed pairs to still match before skipping any records."""
    if not cfg.migration_exclusions:
        return rows

    pending = cfg.migration_exclusions.copy()
    protected = set(pending.values()) - {None}
    included = []
    for row in rows:
        original = str(row.message_id)
        post = str(row.starboard_message_id) if row.starboard_message_id is not None else None
        if original in pending:
            if pending.pop(original) != post:
                raise ConversionBlockedError('excluded starboard post changed, review the original and post IDs')
        elif original in protected or post in protected:
            raise ConversionBlockedError('excluded post overlaps another starboard entry')
        else:
            included.append(row)
    if pending:
        raise ConversionBlockedError('excluded original missing from this guild, review migration exclusions')
    return included


async def copy_entry(starred: StarredMessageDocument, snapshot: MessageDocument, reply_snapshot: MessageDocument | None, effective_author_id: int | None, votes: dict[int, tuple[str, int, bool]], now: int) -> None:
    reaction_repo = _get_reaction_repo()
    entry_repo = _get_entry_repo()
    await _build_and_upsert_entry(starred, snapshot, reply_snapshot, effective_author_id=effective_author_id, now=now)
    for user_id, (emoji, weight, is_super) in votes.items():
        await reaction_repo.upsert_active(_reaction_doc(starred, emoji, user_id, author_id=snapshot.author.id, weight=weight, is_super=is_super, now=now))

    net, positive = await reaction_repo.aggregate_points(starred.message_id)
    await entry_repo.set_points(starred.message_id, net_points=net, positive_points=positive)


async def job_convert_starboard_to_ccboard(guild_id: int, status_msg: discord.Message | None = None, *, dry_run: bool = False, paused_config: GuildConfig | None = None) -> dict[str, int]:
    """one-shot migration: copy starboard records into ccboard_reactions + ccboard_entries.

    idempotent: re-running yields the same final state because every write is an upsert
    and last_synced_at / starboard_message_id are preserved on existing entries.

    dry runs use stored snapshots only. operator calls require a stable, paused configuration.
    """
    sb_repo = _get_starboard_repo()
    cfg = (paused_config or config.guild(guild_id)).ccboard
    if not cfg.emojis:
        logger.warning(f'convert: guild {guild_id} has no ccboard.emojis configured; cannot weight reactions')
        stats = _empty_stats()
        stats['skipped_no_config'] = 1
        return stats

    starred_docs = _reviewed_entries(await sb_repo.all_for_guild(guild_id), cfg)
    if paused_config is not None and any(set(doc.reactions | doc.super_reactions) - cfg.emojis.keys() for doc in starred_docs):
        raise ConversionBlockedError('configure weights for historical emoji before converting')

    now = int(time.time())
    stats = _empty_stats()
    stats['entries_processed'] = len(starred_docs)
    stats['excluded_entries'] = len(cfg.migration_exclusions)
    logger.info(f'convert: loaded [{len(starred_docs)}] starred messages for guild {guild_id} dry_run={dry_run}')

    for index, starred in enumerate(starred_docs):
        snapshot, reply_snapshot = await _resolve_snapshots(starred, cfg, dry_run=dry_run, stats=stats)
        effective_author_id = reply_snapshot.author.id if snapshot.author.bot and reply_snapshot is not None else None
        votes = _project_entry(starred, cfg, stats, credited_author_id=effective_author_id or snapshot.author.id)
        if dry_run:
            continue

        async with get_lock(starred.message_id):
            if paused_config is not None:
                _check_board_settings(paused_config)
            await copy_entry(starred, snapshot, reply_snapshot, effective_author_id, votes, now)

        if (index + 1) % 25 == 0:
            logger.info(f'convert: progress {index + 1}/{len(starred_docs)} entries (guild {guild_id})')

    if paused_config is not None:
        _check_board_settings(paused_config)
    logger.info(f'convert: done for guild {guild_id} dry_run={dry_run} stats={stats}')

    if status_msg is not None and not dry_run:
        try:
            await status_msg.edit(content=(f'Done! Migrated {stats["entries_processed"]:,} entries with {stats["reactions_migrated"]:,} reactions; {stats["discord_fetched"]:,} fetched from discord, {stats["placeholder"]:,} placeholders, {stats["skipped_unweighted_emojis"]:,} skipped reactions on unweighted emojis'))
        except discord.HTTPException as err:
            logger.warning(f'convert: status edit failed: {err}')

    return stats


class ConversionBlockedError(Exception):
    """operator-visible migration precondition."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _check_board_settings(snapshot: GuildConfig) -> None:
    current = config.guild(snapshot.id)
    if current.starboard != snapshot.starboard or current.ccboard != snapshot.ccboard:
        raise ConversionBlockedError('board settings changed during maintenance, inspect the partial run')


_converting: set[int] = set()


def check_conversion(guild_id: int, *, dry_run: bool) -> GuildConfig:
    guild = config.guild(guild_id)
    if guild_id in _converting:
        raise ConversionBlockedError('conversion already running for this guild')
    if not guild.ccboard.emojis:
        raise ConversionBlockedError('configure ccboard emoji weights first')
    if not dry_run:
        if guild.starboard.enabled or guild.ccboard.enabled:
            raise ConversionBlockedError('disable both boards before converting')
        if not guild.starboard.channel_id or guild.ccboard.channel_id != guild.starboard.channel_id:
            raise ConversionBlockedError('use the existing starboard channel for ccboard')
        if guild.starboard.emojis.keys() - guild.ccboard.emojis.keys():
            raise ConversionBlockedError('configure weights for all legacy emoji first')

    return guild


async def convert_guild(guild_id: int, *, dry_run: bool = True, resume: bool = False) -> dict[str, int]:
    if not dry_run:
        from nova_core.ccboard.maintenance import start

        result = await start(guild_id, 'convert', resume=resume, background=False)
        return result['stats']
    check_conversion(guild_id, dry_run=True)
    _converting.add(guild_id)
    try:
        return await job_convert_starboard_to_ccboard(guild_id, dry_run=True, paused_config=None)
    finally:
        _converting.discard(guild_id)
