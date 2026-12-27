# SPDX-License-Identifier: Apache-2.0
"""nova_core.ccboard.duplicates | remove reviewed nested entries without touching their originals."""

import time
from collections import Counter

import discord
import structlog

from nova_core import ccboard
from nova_core.ccboard import auditor, maintenance, migration
from nova_core.ccboard.documents import BoardEntryDocument
from nova_core.ccboard.migration import ConversionBlockedError
from nova_core.ccboard.watcher import board_header_target
from nova_core.client.core import bot
from nova_core.client.messages import message_header
from nova_core.config import GuildConfig


logger = structlog.stdlib.get_logger(__name__)


def _unsafe_link(review: auditor.DuplicateReview, owners: Counter, source: int, bot_id: int) -> bool:
    row = review.rows[source]
    parent = review.parents[source]
    post = row.get('starboard_message_id')
    if parent in review.parents or source in review.parents.values() or row['author_id'] != bot_id:
        return True
    if owners[source] > 1 or (post and (post in review.rows or owners[post] != 1)):
        return True
    return bool(row.get('display_message_ids'))


def _matches_review(review: auditor.DuplicateReview, entry: BoardEntryDocument) -> bool:
    row = review.rows[entry.message_id]
    fields = ('author_id', 'effective_author_id', 'channel_id', 'starboard_message_id')
    return entry.display_message_ids == row.get('display_message_ids', []) and all(getattr(entry, key) == row.get(key) for key in fields)


async def _votes_unchanged(review: auditor.DuplicateReview, message_id: int, guild_id: int) -> bool:
    votes = await migration._get_reaction_repo().list_for_message(message_id, include_removed=False)
    return all(vote.guild_id == guild_id for vote in votes) and {vote.user_id: vote.point_value for vote in votes} == review.votes.get(message_id, {})


async def _check_post(guild: GuildConfig, entry: BoardEntryDocument, counted: dict[int, int], message: discord.Message) -> str | None:
    cfg = guild.ccboard
    target = board_header_target(message_header(message), guild.id, message.author.id, bot.user.id)
    if message.guild is None or message.guild.id != guild.id or message.id != entry.starboard_message_id or message.channel.id != cfg.channel_id or target != (entry.channel_id, entry.message_id):
        return 'post identity mismatch'
    reactions, partial = await auditor.collect_live_reactions(message, configured_emojis=set(cfg.emojis))
    expected = sum(reaction.count for reaction in message.reactions if str(reaction.emoji) in cfg.emojis)
    if partial or len(reactions) != expected:
        return 'incomplete reactions'
    for vote in reactions:
        points = cfg.reaction_points(vote.emoji_str, is_super=vote.is_super)
        if not vote.is_bot_reactor and counted.get(cfg.primary_account(vote.user_id)) != points:
            return 'unmatched live vote'
    return None


async def _delete_post(guild: GuildConfig, entry: BoardEntryDocument, counted: dict[int, int]) -> str:
    cfg = guild.ccboard
    channel = bot.get_channel(cfg.channel_id)
    if not isinstance(channel, discord.abc.Messageable) or getattr(channel, 'guild', None) is None or channel.guild.id != guild.id:
        return 'channel unavailable'
    try:
        message = await channel.fetch_message(entry.starboard_message_id)
        reason = await _check_post(guild, entry, counted, message)
        if reason:
            return reason
        migration._check_board_settings(guild)
        await message.delete()
    except discord.NotFound as err:
        if err.code == 10008:
            return 'missing'
        raise
    return 'deleted'


async def _remove_one(guild: GuildConfig, review: auditor.DuplicateReview, source: int) -> str:
    entries = migration._get_entry_repo()
    parent = review.parents[source]
    entry = await entries.get(source)
    original = await entries.get(parent)
    if not entry or not original or entry.guild_id != guild.id or original.guild_id != guild.id:
        return 'entry unavailable'
    if any(guild.ccboard.is_excluded(key) for key in (source, parent, entry.starboard_message_id) if key):
        return 'protected by migration exclusions'
    for current in (entry, original):
        if not _matches_review(review, current) or not await _votes_unchanged(review, current.message_id, guild.id):
            return 'entry or votes changed'

    author = original.effective_author_id or original.author_id
    votes = review.votes.get(parent, {})
    comparison = auditor.duplicate_votes(guild.ccboard, author, votes, review.votes.get(source, {}))
    if comparison['additional'] or comparison['conflicts'] or comparison['ignored']:
        return 'review stored votes'
    outcome = 'unposted'
    if entry.starboard_message_id is not None:
        outcome = await _delete_post(guild, entry, guild.ccboard.counted_votes(votes, author))
        if outcome not in ('deleted', 'missing'):
            return outcome

    migration._check_board_settings(guild)
    await migration._get_reaction_repo().soft_delete_all_for_message(source, guild_id=guild.id, now=int(time.time()))
    if not await entries.delete_duplicate(entry):
        raise ConversionBlockedError('duplicate changed during removal, inspect the partial run')
    logger.info(f'[{guild!s}] removed duplicate entry {source} post={entry.starboard_message_id} outcome={outcome} original={parent}')
    return outcome


async def remove_duplicates(guild: GuildConfig, revision: str) -> dict:
    """recheck the operator's preview without overwriting an interrupted recovery checkpoint."""
    guild = guild.model_copy(deep=True)
    if guild.ccboard.enabled or guild.starboard.enabled:
        raise ConversionBlockedError('disable both boards before removing duplicates')
    if guild.id in migration._converting:
        raise ConversionBlockedError('maintenance already running for this guild')
    migration._converting.add(guild.id)
    try:
        if (await maintenance.status(guild.id))['state'] == 'running':
            raise ConversionBlockedError('maintenance still running, check ccboard status')
        review = await auditor.review_duplicates(guild, bot.user.id)
        if review.revision != revision:
            raise ConversionBlockedError('duplicate report changed, run ccboard duplicates again')
        owners = Counter(key for row in review.rows.values() for key in [row.get('starboard_message_id'), *row.get('display_message_ids', [])] if key)
        result = {'deleted': 0, 'missing': 0, 'unposted': 0, 'skipped': []}
        for source, parent in sorted(review.parents.items()):
            migration._check_board_settings(guild)
            outcome = 'ambiguous or shared link'
            if not _unsafe_link(review, owners, source, bot.user.id):
                first, second = sorted((source, parent))
                async with ccboard.get_lock(first), ccboard.get_lock(second):
                    try:
                        outcome = await _remove_one(guild, review, source)
                    except discord.HTTPException:
                        logger.warning(f'[{guild!s}] could not verify or delete duplicate for {source}', exc_info=True)
                        outcome = 'discord unavailable'
            if outcome in ('deleted', 'missing', 'unposted'):
                result[outcome] += 1
            else:
                result['skipped'].append({'source': str(source), 'reason': outcome})
        return result
    finally:
        migration._converting.discard(guild.id)
