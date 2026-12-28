# SPDX-License-Identifier: Apache-2.0
"""nova_core.ccboard.manager | settled-entry sync task for the ccboard."""

import time
from datetime import timedelta
from functools import partial
from typing import Literal

import discord
import structlog

from attu_models.personalities import templates
from nova_core.ccboard.builder import format_board_user
from nova_core.ccboard.delivery import deliver, edit_post
from nova_core.ccboard.documents import BoardEntryDocument, credited_author
from nova_core.ccboard.repositories import EntryRepository
from nova_core.client import intake
from nova_core.client.core import config
from nova_core.client.personality import render
from nova_core.client.util import theme_color
from nova_core.config import GuildCCBoard, UnauthorizedGuild
from nova_core.tasks.base import BaseTask


logger = structlog.stdlib.get_logger(__name__)


# --- constants ---


# debounce window in seconds before a dirty entry is considered settled
_SETTLE_SECONDS = 60

# separate per-guild limits for unposted entries and edits
_BATCH_LIMIT = 50

# streak counts that trigger a sweep announcement
_SWEEP_COUNTS = (3, 5, 11)

# how many recent entries to inspect when computing the credited-author streak
_STREAK_WINDOW = 12


# --- helpers ---


def _get_entry_repo() -> EntryRepository:
    """fetch the entry repo singleton wired by database init."""
    from nova_core import ccboard

    if ccboard._entry_repo is None:
        raise RuntimeError('ccboard entry repo not initialized')
    return ccboard._entry_repo


def _qualifies(cfg: GuildCCBoard, entry: BoardEntryDocument) -> bool:
    return cfg.qualifies_for_post(positive_points=entry.positive_points, net_points=entry.net_points)


async def backlog(guild_id: int) -> dict[str, int | bool]:
    cfg = config.guild(guild_id).ccboard
    counts = await _get_entry_repo().backlog(
        guild_id,
        cutoff=int(time.time()) - _SETTLE_SECONDS,
        eligible=partial(intake.allows_entry, guild_id),
        qualifies=partial(_qualifies, cfg),
    )
    return {'enabled': cfg.enabled, 'intake': intake.enabled(guild_id), **counts}


def _lowest_positive_emoji(cfg: GuildCCBoard) -> str | None:
    """return the configured emoji with the smallest positive point value, or None."""
    positives = [(emoji, pts) for emoji, pts in cfg.emojis.items() if pts > 0]
    if not positives:
        return None
    return min(positives, key=lambda kv: kv[1])[0]


def _sweep_message(streak: int, user_id: int, display_names: dict[str, str] | None = None, *, guild_id: int | None = None) -> str | None:
    """return the sweep announcement description for the given streak, or None."""
    mention = format_board_user(user_id, display_names)
    if streak not in _SWEEP_COUNTS:
        return None
    key = f'streak{streak}'
    if guild_id is None:
        return templates('attu', {})[key].format(user=mention)
    return render(guild_id, key, user=mention)


# --- task ---


class ManagerTask(BaseTask):
    """periodically sync settled ccboard entries to discord posts.

    the watcher writes is_dirty=True on every reaction event; this task picks up entries
    whose last_reaction_at is at least 60s old, creates or edits the discord post,
    and clears is_dirty. processing one entry per acquired lock keeps the
    watcher's reaction handler and maintenance commands serialized on the same key.
    """

    name: str = 'CCBoardManager'
    interval: timedelta | None = timedelta(seconds=10)
    run_immediately: bool = False

    def __init__(self) -> None:
        self._applied_links: dict[int, dict[str, str]] = {}

    async def _refresh_links(self, guild_id: int, cfg: GuildCCBoard) -> None:
        """rescore stored reactions after a link change, without publishing unlinked history."""
        from nova_core import ccboard

        if self._applied_links.get(guild_id) == cfg.account_links:
            return
        entries = _get_entry_repo()
        reactions = ccboard._reaction_repo
        if reactions is None:
            return
        rows = await entries.score_rows(guild_id, linked_only=not cfg.account_links)
        votes = await reactions.guild_votes(guild_id) if rows else {}
        changed = 0
        for row in rows:
            message_id = row['message_id']
            author = row.get('effective_author_id') or row['author_id']
            totals = cfg.vote_totals(votes.get(message_id, {}), author)
            if totals == (row['net_points'], row['positive_points']):
                continue
            async with ccboard.get_lock(message_id):
                entry = await entries.get(message_id)
                if entry is None or entry.guild_id != guild_id:
                    continue
                net, positive = await reactions.linked_points(entry, cfg)
                if (net, positive) != (entry.net_points, entry.positive_points):
                    await entries.set_points(message_id, net_points=net, positive_points=positive, linked_score=bool(cfg.account_links), queue_edit=entry.starboard_message_id is not None)
                    changed += 1
        self._applied_links[guild_id] = cfg.account_links.copy()
        if changed:
            logger.info(f'ccboard refreshed [{changed}] scores after account changes for guild {guild_id}')

    async def on_start(self) -> None:
        await config.wait_for_ready()

    async def run(self) -> None:
        ready = {}
        for guild_id in list(config.authorized_guilds):
            try:
                cfg = config.guild(guild_id).ccboard
                if not cfg.enabled or not intake.enabled(guild_id):
                    continue
                await self._refresh_links(guild_id, cfg)
            except UnauthorizedGuild:
                continue
            except Exception:
                logger.exception(f'ccboard manager: score refresh failed for guild {guild_id}')
                continue
            ready[guild_id] = cfg

        # service new posts across all guilds before starting historical edits
        for posted in (False, True):
            for guild_id, cfg in ready.items():
                try:
                    await self._drain(guild_id, cfg, posted=posted)
                except Exception:
                    logger.exception(f'ccboard manager: queue failed for guild {guild_id} posted={posted}')

    async def _drain(self, guild_id: int, cfg: GuildCCBoard, *, posted: bool) -> None:
        from nova_core import ccboard

        repo = _get_entry_repo()
        now = int(time.time())
        batch = await repo.find_settled(
            guild_id,
            now=now,
            debounce_seconds=_SETTLE_SECONDS,
            limit=_BATCH_LIMIT,
            posted=posted,
            eligible=partial(intake.allows_entry, guild_id),
            prioritize=None if posted else partial(_qualifies, cfg),
        )
        for queued in batch:
            async with ccboard.get_lock(queued.message_id):
                if config.guild(guild_id).ccboard is not cfg:
                    return
                # votes or a board link may have changed while earlier sends waited
                entry = await repo.get(queued.message_id)
                if entry is None or not entry.is_dirty or entry.last_reaction_at > now - _SETTLE_SECONDS:
                    continue
                if (entry.starboard_message_id is not None) != posted or not intake.allows_entry(guild_id, entry):
                    continue
                try:
                    if await self._sync_post(entry, cfg) != 'requeue':
                        await repo.mark_synced(entry.message_id, now=now)
                except Exception:
                    logger.exception(f'ccboard manager: sync failed for message {entry.message_id}')

    async def _sync_post(self, entry: BoardEntryDocument, cfg: GuildCCBoard) -> Literal['requeue'] | None:  # noqa: PLR0911, PLR0912 - branchy create/update/replace logic with multiple discord error cases
        """return requeue to keep a missing post dirty for chronological publication."""
        from nova_core.ccboard.watcher import is_board_output
        from nova_core.client.core import bot

        entry_repo = _get_entry_repo()
        if entry.snapshot.author.bot and (entry.snapshot.refs.starboard_post or await is_board_output(entry.guild_id, entry.message_id, entry.author_id, entry.snapshot.content.text)):
            logger.warning(f'[{entry.guild_id}] ccboard skipped nested entry {entry.message_id}')
            return None

        qualifies = _qualifies(cfg, entry)
        if entry.starboard_message_id is None and not qualifies:
            return None

        channel = bot.get_channel(cfg.channel_id)
        if channel is None:
            try:
                channel = await bot.fetch_channel(cfg.channel_id)
            except Exception as err:
                logger.warning(f'ccboard manager: channel {cfg.channel_id} unavailable: {err}')
                return 'requeue'

        # no post yet: create one and announce sweeps on success
        if entry.starboard_message_id is None:
            await self._create_post(entry, cfg, channel)
            return None

        # post exists: edit in place, falling back to recreate / reply on errors
        try:
            await edit_post(entry, cfg, channel, entry.starboard_message_id)
            logger.debug(f'ccboard manager: updated post {entry.starboard_message_id} for message {entry.message_id}')
        except discord.NotFound:
            # an externally deleted post must qualify again before replacement
            logger.warning(f'ccboard manager: post {entry.starboard_message_id} not found, clearing reference')
            await entry_repo.set_starboard_message(entry.message_id, None)
            entry.starboard_message_id = None
            return 'requeue' if qualifies else None
        except discord.Forbidden:
            if not qualifies:
                return None
            # uneditable post (legacy bot's message); reply once to keep a jump path
            if entry.reply_created:
                logger.debug(f'ccboard manager: skipping repeat reply for uneditable post {entry.starboard_message_id}')
                return None
            # a permission loss on our own post must never change its permalink
            old_post = await channel.fetch_message(entry.starboard_message_id)
            if old_post.author.id == bot.user.id:
                raise
            logger.warning(f'ccboard manager: cannot edit post {entry.starboard_message_id}, sending reply')
            try:
                try:
                    old = channel.get_partial_message(entry.starboard_message_id)
                    new_msg = await deliver(entry, cfg, channel.guild, channel.send, reference=old)
                except discord.NotFound:
                    new_msg = await deliver(entry, cfg, channel.guild, channel.send)
                await entry_repo.set_starboard_message(entry.message_id, new_msg.id)
                await entry_repo.set_reply_created(entry.message_id)
                emoji = _lowest_positive_emoji(cfg)
                if emoji is not None:
                    try:
                        await new_msg.add_reaction(emoji)
                    except Exception as react_err:
                        logger.warning(f'ccboard manager: failed to add reaction {emoji} to replacement post: {react_err}')
                logger.info(f'ccboard manager: replaced uneditable post {entry.starboard_message_id} with {new_msg.id} for message {entry.message_id}')
            except Exception:
                logger.exception(f'ccboard manager: failed to send replacement for post {entry.starboard_message_id}')
                return 'requeue'
        except Exception:
            logger.exception(f'ccboard manager: failed to update post {entry.starboard_message_id}')
            return 'requeue'
        return None

    async def _create_post(
        self,
        entry: BoardEntryDocument,
        cfg: GuildCCBoard,
        channel,
    ) -> None:
        """send a new ccboard post, persist the id, react, and announce sweeps.

        if the db write fails after the discord send succeeded, delete the orphan post and
        re-raise so the next tick retries cleanly.
        """
        entry_repo = _get_entry_repo()
        new_msg = await deliver(entry, cfg, channel.guild, channel.send)
        try:
            await entry_repo.set_starboard_message(entry.message_id, new_msg.id)
        except Exception:
            # discord post created but db write failed; delete the orphan so the next tick
            # can retry without leaving a duplicate
            logger.exception(f'ccboard manager: failed to record post {new_msg.id} for message {entry.message_id}; deleting orphan')
            try:
                await new_msg.delete()
            except Exception:
                logger.exception(f'ccboard manager: failed to delete orphan post {new_msg.id}; manual cleanup may be needed')
            raise

        emoji = _lowest_positive_emoji(cfg)
        if emoji is not None:
            try:
                await new_msg.add_reaction(emoji)
            except Exception as err:
                logger.warning(f'ccboard manager: failed to add reaction {emoji} to post {new_msg.id}: {err}')

        logger.info(f'ccboard manager: created post {new_msg.id} for message {entry.message_id} (net={entry.net_points} positive={entry.positive_points})')
        await self._announce_sweep(entry, cfg, channel)

    async def _announce_sweep(self, entry: BoardEntryDocument, cfg: GuildCCBoard, channel) -> None:
        """check for a sweep milestone and announce it; never blocks post creation."""
        credited = credited_author(entry.author_id, is_bot=entry.snapshot.author.bot, effective_author_id=entry.effective_author_id)
        if credited is None:
            return
        credited = cfg.primary_account(credited)

        try:
            entry_repo = _get_entry_repo()
            recent = await entry_repo.recent_authors(entry.guild_id, limit=_STREAK_WINDOW)
            streak = 0
            for author in recent:
                if author is None or cfg.primary_account(author) != credited:
                    break
                streak += 1
            if streak not in _SWEEP_COUNTS:
                return
            description = _sweep_message(streak, credited, cfg.display_names, guild_id=entry.guild_id)
            if description is None:
                return
            embed = discord.Embed(color=theme_color(), description=description)
            await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
            logger.info(f'ccboard manager: sweep announced for author {credited} streak {streak}')
        except Exception:
            logger.exception('ccboard manager: sweep announcement failed')


# singleton instance for registration
manager_task = ManagerTask()


logger.info('registered: ccboard manager')
