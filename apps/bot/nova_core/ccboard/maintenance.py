# SPDX-License-Identifier: Apache-2.0
"""nova_core.ccboard.maintenance | resumable linked edits and recovery."""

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

from nova_core.ccboard import get_lock, guards, watcher
from nova_core.ccboard.delivery import edit_post
from nova_core.ccboard.guards import MaintenanceBlockedError
from nova_core.ccboard.repositories import MaintenanceRepository
from nova_core.client import intake
from nova_core.client.core import bot, config
from nova_core.config import GuildConfig


logger = structlog.stdlib.get_logger(__name__)
Operation = Literal['linked', 'recover']
# reserve capacity for interactive traffic across all guilds
_edit_starts: deque[float] = deque(maxlen=10)
_LEASE_SECONDS = 120


class RecoveryCursor(BaseModel):
    dry_run: bool
    cutoff: int
    before: int
    after: int | None = None


class Progress(BaseModel):
    operation: Literal['convert', 'linked', 'recover']
    fingerprint: str
    total: int
    stats: dict[str, int]
    completed: int = 0
    recovery: RecoveryCursor | None = None
    state: Literal['running', 'interrupted', 'complete'] = 'running'
    updated_at: int = 0
    revision: str | None = None
    reason: str | None = None

    def report(self) -> dict:
        result = self.model_dump(exclude={'revision', 'fingerprint', 'recovery'})
        if self.recovery:
            result['dry_run'] = self.recovery.dry_run
        if self.expired():
            result['state'] = 'interrupted'
        return result

    def expired(self) -> bool:
        return self.state == 'running' and time.time() - self.updated_at >= _LEASE_SECONDS


def _repo() -> MaintenanceRepository:
    return MaintenanceRepository(watcher._get_entry_repo().db)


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
        raise MaintenanceBlockedError('another worker owns the checkpoint')
    progress.revision = revision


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
    guards.check_board_settings(guild)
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
        entry = await watcher._get_entry_repo().get(original)
        if not entry or entry.guild_id != guild.id or entry.starboard_message_id != post:
            return 'changed'
        if cfg.is_excluded(original) or cfg.is_excluded(post) or not intake.allows_entry(guild.id, entry):
            return 'excluded'
        channel = bot.get_channel(cfg.channel_id) or await bot.fetch_channel(cfg.channel_id)
        guards.check_board_settings(guild)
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
        raise MaintenanceBlockedError('missing recovery cursor')
    while True:
        guards.check_board_settings(guild)
        stats = progress.stats.copy()
        page = auditor_task.discover_page(guild, channel_id, after=cursor.after or cursor.cutoff, before=cursor.before, dry_run=cursor.dry_run, stats=stats)
        after = await _with_lease(guild.id, progress, page)
        guards.check_board_settings(guild)
        if after is None:
            cursor.after = None
            return stats
        if not (cursor.after or cursor.cutoff) < after < cursor.before:
            raise MaintenanceBlockedError('history cursor did not advance')
        cursor.after = after
        progress.stats = stats
        await _save(guild.id, progress)


async def _process(guild: GuildConfig, progress: Progress, targets: list) -> None:
    for index in range(progress.completed, progress.total):
        guards.check_board_settings(guild)
        if progress.operation == 'recover':
            stats = await _recover_channel(guild, progress, targets[index])
        else:
            outcome = await _linked_edit(guild, progress, *targets[index])
            stats = progress.stats.copy()
            stats[outcome] += 1
            if outcome != 'edited':
                logger.warning(f'[{guild!s}] ccboard skipped post {targets[index][1]} reason={outcome}')
        guards.check_board_settings(guild)
        progress.stats = stats
        progress.completed += 1
        await _save(guild.id, progress)
        if progress.completed % 25 == 0:
            logger.info(f'[{guild!s}] ccboard {progress.operation} processed [{progress.completed}/{progress.total}]')
    progress.state = 'complete'
    await _save(guild.id, progress)
    logger.info(f'[{guild!s}] ccboard {progress.operation} complete [{progress.completed}] stats={progress.stats}')


async def _run(guild: GuildConfig, progress: Progress, targets: list) -> None:
    try:
        await _process(guild, progress, targets)
    except (Exception, asyncio.CancelledError) as error:
        progress.state = 'interrupted'
        progress.reason = error.reason if isinstance(error, MaintenanceBlockedError) else 'check bot logs before resuming'
        await _save(guild.id, progress)
        raise
    finally:
        guards.running.discard(guild.id)


def _check_previous(previous: Progress | None, operation: Operation, *, resume: bool) -> None:
    if previous and previous.state == 'running' and not previous.expired():
        raise MaintenanceBlockedError('maintenance already running, check ccboard status')
    # retired fingerprints included settings that no longer exist. never resume
    # a different set of targets under an old checkpoint.
    if previous and not previous.fingerprint.startswith('ccboard:'):
        if resume:
            raise MaintenanceBlockedError('start a fresh maintenance run after board retirement')
        return
    if resume:
        if not previous or previous.operation != operation or previous.state == 'complete':
            raise MaintenanceBlockedError('no interrupted run for this operation')
    elif previous and previous.state != 'complete':
        raise MaintenanceBlockedError('checkpoint already contains partial work, inspect status and resume')


def _resume(previous: Progress, targets: list, fingerprint: str, *, dry_run: bool) -> None:
    if previous.fingerprint != fingerprint or previous.total != len(targets):
        raise MaintenanceBlockedError('board settings or source changed since the checkpoint')
    if previous.operation == 'recover' and (previous.recovery is None or previous.recovery.dry_run != dry_run):
        raise MaintenanceBlockedError('resume recovery with the original confirmation mode')
    previous.state = 'running'
    previous.reason = None


async def _recovery_targets(guild_id: int) -> list[int]:
    from nova_core.tasks.message_backfill import board_channels

    guild = bot.get_guild(guild_id)
    if guild is None or guild.me is None:
        raise MaintenanceBlockedError('guild unavailable for board recovery')
    known = await watcher._get_entry_repo().distinct_channel_ids(guild_id)
    return sorted(set(known).union(await board_channels(guild)))


async def _prepare(guild: GuildConfig, operation: Operation, *, resume: bool, dry_run: bool) -> tuple[Progress, list]:
    stored = await _repo().load(guild.id)
    previous = Progress.model_validate(stored) if stored else None
    _check_previous(previous, operation, resume=resume)
    fingerprint = 'ccboard:' + hashlib.sha256(json.dumps(guild.ccboard.model_dump(mode='json'), sort_keys=True).encode()).hexdigest()
    entries = watcher._get_entry_repo()
    if operation == 'recover':
        targets = stored['targets'] if resume and stored else await _recovery_targets(guild.id)
        stats = dict.fromkeys(('messages', 'scanned', 'untracked', 'skipped_channels'), 0)
        stats.update({'would_create': 0} if dry_run else {'created': 0, 'unavailable': 0})
    else:
        targets = stored['targets'] if resume and stored else await entries.linked_posts(guild.id)
        stats = dict.fromkeys(('edited', 'changed', 'missing', 'forbidden', 'excluded'), 0)

    if resume and previous is not None:
        _resume(previous, targets, fingerprint, dry_run=dry_run)
        progress = previous
    else:
        progress = Progress(operation=operation, fingerprint=fingerprint, total=len(targets), stats=stats, revision=previous.revision if previous else None)
        if operation == 'recover':
            now = datetime.now(UTC)
            progress.recovery = RecoveryCursor(dry_run=dry_run, cutoff=discord.utils.time_snowflake(now - timedelta(days=30), high=True), before=discord.utils.time_snowflake(now))
    guards.check_board_settings(guild)
    await _save(guild.id, progress, targets=None if resume else targets)
    return progress, targets


async def start(guild_id: int, operation: Operation, *, resume: bool, dry_run: bool = True, background: bool = True) -> dict:
    from nova_core import ccboard
    from nova_core.tasks import scheduler

    guild = config.guild(guild_id).model_copy(deep=True)
    if operation == 'recover':
        if ccboard._entry_repo is None or ccboard._reaction_repo is None:
            raise MaintenanceBlockedError('ccboard repos not initialized')
        if not guild.ccboard.enabled or not guild.ccboard.emojis:
            raise MaintenanceBlockedError('ccboard is disabled or has no configured emojis')
    elif operation != 'linked' or not guild.ccboard.channel_id:
        raise MaintenanceBlockedError('configure the ccboard channel first')
    if guild_id in guards.running:
        raise MaintenanceBlockedError('maintenance already running for this guild')
    guards.running.add(guild_id)
    try:
        progress, targets = await _prepare(guild, operation, resume=resume, dry_run=dry_run)
        if background:
            scheduler.add_job(_run(guild, progress, targets), 'Job', 'ccboard', operation, guild_id)
        else:
            await _run(guild, progress, targets)
        return progress.report()
    except (Exception, asyncio.CancelledError):
        guards.running.discard(guild_id)
        raise
