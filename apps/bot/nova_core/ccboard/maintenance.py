# SPDX-License-Identifier: Apache-2.0
"""nova_core.ccboard.maintenance | resumable conversion, linked edits and recovery."""

import asyncio
import hashlib
import json
import time
from asyncio import sleep
from collections import deque
from collections.abc import Coroutine
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import uuid4

import discord
import structlog
from pydantic import BaseModel

from attu_models import MessageDocument
from nova_core.ccboard import get_lock, migration
from nova_core.ccboard.delivery import edit_post
from nova_core.ccboard.migration import ConversionBlockedError
from nova_core.ccboard.repositories import MaintenanceRepository
from nova_core.client import intake
from nova_core.client.core import bot, config
from nova_core.config import GuildConfig
from nova_core.starboard.documents import StarredMessageDocument


logger = structlog.stdlib.get_logger(__name__)
Operation = Literal['convert', 'linked', 'recover']
# reserve capacity for interactive traffic across all guilds
_edit_starts: deque[float] = deque(maxlen=10)
_LEASE_SECONDS = 120


class PendingCopy(BaseModel):
    snapshot: MessageDocument
    reply: MessageDocument | None
    stats: dict[str, int]


class RecoveryCursor(BaseModel):
    dry_run: bool
    cutoff: int
    before: int
    after: int | None = None


class Progress(BaseModel):
    operation: Operation
    fingerprint: str
    total: int
    stats: dict[str, int]
    completed: int = 0
    pending: PendingCopy | None = None
    recovery: RecoveryCursor | None = None
    state: Literal['running', 'interrupted', 'complete'] = 'running'
    updated_at: int = 0
    revision: str | None = None
    reason: str | None = None

    def report(self) -> dict:
        result = self.model_dump(exclude={'pending', 'revision', 'fingerprint', 'recovery'})
        if self.recovery:
            result['dry_run'] = self.recovery.dry_run
        if self.expired():
            result['state'] = 'interrupted'
        return result

    def expired(self) -> bool:
        return self.state == 'running' and time.time() - self.updated_at >= _LEASE_SECONDS


def _repo() -> MaintenanceRepository:
    return MaintenanceRepository(migration._get_entry_repo().db)


async def status(guild_id: int) -> dict:
    config.guild(guild_id)
    row = await _repo().load(guild_id)
    return Progress.model_validate(row).report() if row else {'state': 'idle'}


async def _save(guild_id: int, progress: Progress, *, targets: list | None = None) -> None:
    previous = progress.revision
    revision = uuid4().hex
    progress.updated_at = int(time.time())
    data = progress.model_dump()
    data['revision'] = revision
    if targets is not None:
        data['targets'] = targets
    if not await _repo().save(guild_id, data, previous=previous):
        raise ConversionBlockedError('another worker owns the checkpoint')
    progress.revision = revision


async def _convert_one(guild: GuildConfig, row: StarredMessageDocument, progress: Progress) -> dict[str, int]:
    cfg = guild.ccboard
    if progress.pending is None:
        stats = progress.stats.copy()
        snapshot, reply = await migration._resolve_snapshots(row, cfg, dry_run=False, stats=stats)
        await migration.check_sources(guild.id, snapshot, reply)
        progress.pending = PendingCopy(snapshot=snapshot, reply=reply, stats=stats)
        await _save(guild.id, progress)
    pending = progress.pending
    stats = pending.stats.copy()
    author = pending.reply.author.id if pending.snapshot.author.bot and pending.reply else None
    votes = migration._project_entry(row, cfg, stats, credited_author_id=author or pending.snapshot.author.id)
    async with get_lock(row.message_id):
        migration._check_board_settings(guild)
        await migration.copy_entry(row, pending.snapshot, pending.reply, author, votes, int(time.time()), cfg)
    stats['entries_processed'] += 1
    return stats


async def _wait_for_capacity() -> None:
    # pycord handles route resets and global retries. only bound maintenance starts here
    while len(_edit_starts) == _edit_starts.maxlen:
        delay = _edit_starts[0] + 1 - time.monotonic()
        if delay <= 0:
            break
        await sleep(delay)
    _edit_starts.append(time.monotonic())


async def _linked_edit(guild: GuildConfig, progress: Progress, original: int, post: int) -> str:
    await _wait_for_capacity()
    migration._check_board_settings(guild)
    return await _with_lease(guild.id, progress, _edit_one(guild, original, post))


async def _with_lease[T](guild_id: int, progress: Progress, work: Coroutine[Any, Any, T]) -> T:
    """keep ownership during Discord waits without advancing the saved cursor."""
    task = asyncio.create_task(work)
    try:
        while not (await asyncio.wait({task}, timeout=_LEASE_SECONDS / 3))[0]:
            await _save(guild_id, progress)
        return task.result()
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def _edit_one(guild: GuildConfig, original: int, post: int) -> str:
    cfg = guild.ccboard
    async with get_lock(original):
        entry = await migration._get_entry_repo().get(original)
        if not entry or entry.guild_id != guild.id or entry.starboard_message_id != post:
            return 'changed'
        if cfg.is_excluded(original) or cfg.is_excluded(post) or not intake.allows_entry(guild.id, entry):
            return 'excluded'
        channel = bot.get_channel(cfg.channel_id) or await bot.fetch_channel(cfg.channel_id)
        migration._check_board_settings(guild)
        try:
            await edit_post(entry, cfg, channel, post)
        except discord.NotFound:
            return 'missing'
        except discord.Forbidden:
            return 'forbidden'
        return 'edited'


async def _recover_channel(guild: GuildConfig, progress: Progress, channel_id: int) -> dict[str, int]:
    from nova_core.ccboard.auditor import auditor_task

    cursor = progress.recovery
    if cursor is None:
        raise ConversionBlockedError('missing recovery cursor')
    while True:
        migration._check_board_settings(guild)
        stats = progress.stats.copy()
        page = auditor_task.discover_page(guild, channel_id, after=cursor.after or cursor.cutoff, before=cursor.before, dry_run=cursor.dry_run, stats=stats)
        after = await _with_lease(guild.id, progress, page)
        migration._check_board_settings(guild)
        if after is None:
            cursor.after = None
            return stats
        if not (cursor.after or cursor.cutoff) < after < cursor.before:
            raise ConversionBlockedError('history cursor did not advance')
        cursor.after = after
        progress.stats = stats
        await _save(guild.id, progress)


async def _process(guild: GuildConfig, progress: Progress, rows: list[StarredMessageDocument], targets: list) -> None:
    for index in range(progress.completed, progress.total):
        if progress.operation == 'convert':
            await sleep(0.05)
        migration._check_board_settings(guild)
        if progress.operation == 'convert':
            stats = await _convert_one(guild, rows[index], progress)
        elif progress.operation == 'recover':
            stats = await _recover_channel(guild, progress, targets[index])
        else:
            outcome = await _linked_edit(guild, progress, *targets[index])
            stats = progress.stats.copy()
            stats[outcome] += 1
            if outcome != 'edited':
                logger.warning(f'[{guild!s}] ccboard skipped post {targets[index][1]} reason={outcome}')
        migration._check_board_settings(guild)
        progress.stats = stats
        progress.pending = None
        progress.completed += 1
        await _save(guild.id, progress)
        if progress.completed % 25 == 0:
            logger.info(f'[{guild!s}] ccboard {progress.operation} processed [{progress.completed}/{progress.total}]')
    progress.state = 'complete'
    await _save(guild.id, progress)
    logger.info(f'[{guild!s}] ccboard {progress.operation} complete [{progress.completed}] stats={progress.stats}')


async def _run(guild: GuildConfig, progress: Progress, rows: list[StarredMessageDocument], targets: list) -> None:
    try:
        await _process(guild, progress, rows, targets)
    except (Exception, asyncio.CancelledError) as error:
        progress.state = 'interrupted'
        progress.reason = error.reason if isinstance(error, ConversionBlockedError) else 'check bot logs before resuming'
        await _save(guild.id, progress)
        raise
    finally:
        migration._converting.discard(guild.id)


async def _verify_copy(guild: GuildConfig, rows: list[StarredMessageDocument], progress: Progress) -> None:
    """allow only completed entries and a partial write of the pending message."""
    entries = await _repo().imported_entries(guild.id)
    votes = await _repo().imported_votes(guild.id)
    mismatch = 'destination changed since the checkpoint, inspect the partial copy'
    for index, row in enumerate(rows[: progress.completed + int(progress.pending is not None)]):
        entry = entries.pop(row.message_id, None)
        actual = votes.pop(row.message_id, {})
        partial = index == progress.completed
        if not entry:
            if partial and not actual:
                continue
            raise ConversionBlockedError(mismatch)
        if entry['is_dirty'] or entry['starboard_message_id'] != row.starboard_message_id:
            raise ConversionBlockedError(mismatch)
        author = entry['effective_author_id'] or entry['author_id']
        expected = migration._project_entry(row, guild.ccboard, migration._empty_stats(), credited_author_id=author)
        if partial:
            pending = progress.pending
            expected_author = pending.reply.author.id if pending and pending.reply and pending.snapshot.author.bot else None
            if not pending or entry['effective_author_id'] != expected_author or entry['author_id'] != pending.snapshot.author.id:
                raise ConversionBlockedError(mismatch)
            if not actual.items() <= expected.items():
                raise ConversionBlockedError(mismatch)
            continue
        totals = guild.ccboard.vote_totals({user: vote[1] for user, vote in expected.items()}, author)
        if actual != expected or (entry['net_points'], entry['positive_points']) != totals:
            raise ConversionBlockedError(mismatch)
    if entries or votes:
        raise ConversionBlockedError(mismatch)


def _check_previous(previous: Progress | None, operation: Operation, *, resume: bool) -> None:
    if previous and previous.state == 'running' and not previous.expired():
        raise ConversionBlockedError('maintenance already running, check ccboard status')
    if resume:
        if not previous or previous.operation != operation or previous.state == 'complete':
            raise ConversionBlockedError('no interrupted run for this operation')
    elif previous and previous.state != 'complete':
        raise ConversionBlockedError('checkpoint already contains partial work, inspect status and resume')


async def _resume(guild: GuildConfig, previous: Progress, rows: list[StarredMessageDocument], targets: list, fingerprint: str, *, dry_run: bool) -> None:
    if previous.fingerprint != fingerprint or previous.total != len(rows) + len(targets):
        raise ConversionBlockedError('board settings or source changed since the checkpoint')
    if previous.operation == 'convert':
        await _verify_copy(guild, rows, previous)
    if previous.operation == 'recover' and (previous.recovery is None or previous.recovery.dry_run != dry_run):
        raise ConversionBlockedError('resume recovery with the original confirmation mode')
    previous.state = 'running'
    previous.reason = None


async def _prepare(guild: GuildConfig, operation: Operation, *, resume: bool, dry_run: bool) -> tuple[Progress, list[StarredMessageDocument], list]:
    stored = await _repo().load(guild.id)
    previous = Progress.model_validate(stored) if stored else None
    _check_previous(previous, operation, resume=resume)
    # preserve checkpoints created before these optional maps existed
    omitted = {key for key in ('migration_overrides', 'display_names', 'shared_credit_bots') if not getattr(guild.ccboard, key)}
    settings = guild.ccboard.model_dump(mode='json', exclude=omitted)
    fingerprint = hashlib.sha256(json.dumps([guild.starboard.model_dump(mode='json'), settings], sort_keys=True).encode())
    rows = []
    targets = []
    entries = migration._get_entry_repo()
    if operation == 'convert':
        if not resume and (await entries.has_guild_data(guild.id) or await migration._get_reaction_repo().has_guild_data(guild.id)):
            raise ConversionBlockedError('ccboard already contains data, inspect the destination before proceeding')
        stats = migration._empty_stats()
        source = await migration._get_starboard_repo().all_for_guild(guild.id)
        source.sort(key=lambda row: row.message_id)
        included = migration._reviewed_entries(source, guild.ccboard)
        if guild.ccboard.migration_overrides:
            for original in included:
                fingerprint.update(original.model_dump_json().encode())
        rows = await migration.apply_overrides(included, guild.ccboard, migration._get_message_repo(), stats)
        rows.sort(key=lambda row: row.message_id)
        for row in rows:
            if set(row.reactions | row.super_reactions) - guild.ccboard.emojis.keys():
                raise ConversionBlockedError('configure weights for historical emoji before converting')
            fingerprint.update(row.model_dump_json().encode())
        stats['excluded_entries'] = len(guild.ccboard.migration_exclusions)
    elif operation == 'recover':
        targets = stored['targets'] if resume and stored else sorted(await entries.distinct_channel_ids(guild.id))
        stats = dict.fromkeys(('messages', 'scanned', 'untracked', 'skipped_channels'), 0)
        stats.update({'would_create': 0} if dry_run else {'created': 0, 'unavailable': 0})
    else:
        targets = stored['targets'] if resume and stored else await entries.linked_posts(guild.id)
        stats = dict.fromkeys(('edited', 'changed', 'missing', 'forbidden', 'excluded'), 0)

    if resume and previous is not None:
        await _resume(guild, previous, rows, targets, fingerprint.hexdigest(), dry_run=dry_run)
        progress = previous
    else:
        progress = Progress(operation=operation, fingerprint=fingerprint.hexdigest(), total=len(rows) + len(targets), stats=stats, revision=previous.revision if previous else None)
        if operation == 'recover':
            now = datetime.now(UTC)
            progress.recovery = RecoveryCursor(dry_run=dry_run, cutoff=discord.utils.time_snowflake(now - timedelta(days=30), high=True), before=discord.utils.time_snowflake(now))
    migration._check_board_settings(guild)
    await _save(guild.id, progress, targets=None if resume else targets)
    return progress, rows, targets


async def start(guild_id: int, operation: Operation, *, resume: bool, dry_run: bool = True, background: bool = True) -> dict:
    from nova_core import ccboard
    from nova_core.tasks import scheduler

    guild = config.guild(guild_id).model_copy(deep=True)
    if operation == 'convert':
        migration.check_conversion(guild_id, dry_run=False)
    elif operation == 'recover':
        if ccboard._entry_repo is None or ccboard._reaction_repo is None:
            raise ConversionBlockedError('ccboard repos not initialized')
        if not guild.ccboard.enabled or not guild.ccboard.emojis:
            raise ConversionBlockedError('ccboard is disabled or has no configured emojis')
    elif guild.starboard.enabled or not guild.ccboard.channel_id:
        raise ConversionBlockedError('disable starboard and configure the ccboard channel first')
    if guild_id in migration._converting:
        raise ConversionBlockedError('maintenance already running for this guild')
    migration._converting.add(guild_id)
    try:
        progress, rows, targets = await _prepare(guild, operation, resume=resume, dry_run=dry_run)
        if background:
            scheduler.add_job(_run(guild, progress, rows, targets), 'Job', 'ccboard', operation, guild_id)
        else:
            await _run(guild, progress, rows, targets)
        return progress.report()
    except (Exception, asyncio.CancelledError):
        migration._converting.discard(guild_id)
        raise
