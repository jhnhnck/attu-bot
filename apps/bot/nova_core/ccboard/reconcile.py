# SPDX-License-Identifier: Apache-2.0
"""nova_core.ccboard.reconcile | compare physical vote sources and queue board updates."""

import asyncio
import time
from dataclasses import replace

import discord
import structlog

from nova_core import ccboard
from nova_core.ccboard import inventory
from nova_core.ccboard.auditor import PassResult, _apply_diff, _compute_diff, _credited_author_id, _diff_details, _LiveReaction, _ReconcileDiff, _summarize_diff
from nova_core.ccboard.watcher import _get_entry_repo
from nova_core.client.util import format_message_link


logger = structlog.stdlib.get_logger(__name__)


def _diff(scan: inventory.Inventory) -> _ReconcileDiff:
    target = scan.target
    cfg = target.settings
    active = {user: row for user, row in target.votes.items() if not row.removed}
    protected = {user for user, row in active.items() if row.source_message_id in scan.incomplete or target.channels.get(row.source_message_id) != row.source_channel_id}
    observed = [replace(row, source_message_id=source, source_channel_id=target.channels[source]) for source, rows in scan.rows.items() for row in rows if row.user_id not in protected]

    def priority(row: _LiveReaction) -> tuple:
        old = active.get(row.user_id)
        matches = old and (old.source_message_id, old.emoji_str, old.is_super) == (row.source_message_id, row.emoji_str, row.is_super)
        return not matches, row.source_message_id, row.emoji_str, not row.is_super

    return _compute_diff(
        live_rows=sorted(observed, key=priority),
        db_active={user: row for user, row in active.items() if user not in protected},
        credited_author_id=_credited_author_id(target.entry),
        partial=False,
        weights_updated_at=cfg.weights_updated_at,
        cfg=cfg,
    )


def _project(scan: inventory.Inventory, diff: _ReconcileDiff) -> tuple[int, int]:
    cfg = scan.target.settings
    votes = {user: row.point_value for user, row in scan.target.votes.items() if not row.removed}
    for row in diff.to_remove:
        votes.pop(row.user_id, None)
    for row in [*diff.to_add, *(r for r, _ in diff.to_replace), *diff.to_recount]:
        votes[row.user_id] = cfg.reaction_points(row.emoji_str, is_super=row.is_super)
    return cfg.vote_totals(votes, _credited_author_id(scan.target.entry))


def _publication(scan: inventory.Inventory, net: int, positive: int) -> tuple[str, bool]:
    entry = scan.target.entry
    cfg = scan.target.settings
    board = entry.starboard_message_id
    if not cfg.channel_id or (not board and scan.partial):
        return 'publication paused', False
    if board in scan.missing:
        if scan.incomplete - {board}:
            return 'board post missing, waiting for a complete check', False
        return 'board post missing, recovery queued', True
    if board and board not in scan.verified:
        return 'board post unavailable', False
    if board:
        return 'post refresh queued', True
    qualifies = cfg.qualifies_for_post(net_points=net, positive_points=positive)
    return ('post creation queued' if qualifies else 'below threshold'), qualifies


async def _finish(scan: inventory.Inventory, *, dry_run: bool, refresh: bool) -> PassResult:
    target = scan.target
    entry = target.entry
    cfg = target.settings
    diff = _diff(scan)
    details = _diff_details(diff, partial=scan.partial)
    net, positive = _project(scan, diff)
    status, eligible = _publication(scan, net, positive)
    changed = bool(diff.to_add or diff.to_replace or diff.to_recount or diff.to_remove or (net, positive) != (entry.net_points, entry.positive_points))
    queue = eligible and (refresh or changed)
    result = PassResult(kind='reconcile_entry', dry_run=dry_run, summary='skipped, incomplete source or insufficient voter history', details=details)
    board = entry.starboard_message_id
    if board and board in scan.verified:
        details['link'] = format_message_link(entry.guild_id, cfg.channel_id, board)
    if entry.message_id not in scan.verified:
        result.user_error = 'the original is unavailable, so I left the votes unchanged'
        return result
    if not target.votes and (entry.net_points or entry.positive_points):
        result.user_error = 'the stored score has no voter records, so I left it unchanged'
        return result
    if target.new and (not diff.to_add or scan.partial):
        result.user_error = 'no confirmed votes to recover' if not scan.partial else 'could not finish checking that message'
        return result
    result.summary = _summarize_diff(diff, partial=scan.partial, dry_run=dry_run, message_id=entry.message_id, applied=changed or queue)
    details.update(net=net)
    if refresh and not dry_run:
        details['status'] = status
    if dry_run or not (changed or queue):
        return result
    entries = _get_entry_repo()
    if target.new:
        await entries.upsert(entry)
    await _apply_diff(diff=diff, entry=entry, cfg=cfg, now=int(time.time()))
    await entries.set_points(entry.message_id, net_points=net, positive_points=positive, linked_score=bool(cfg.account_links), queue_edit=queue)
    result.mutated = True
    return result


async def reconcile_link(caller: discord.Member, link: str, *, dry_run: bool, refresh: bool = False, discover: bool = False) -> PassResult:
    """share inventory and writes across explicit finds and routine audits."""
    try:
        target = await inventory.resolve_target(caller, link, recover=(refresh or discover) and not dry_run)
        if not target.settings.emojis:
            return PassResult(kind='reconcile_entry', dry_run=dry_run, summary='no configured voting emojis', user_error='ccboard has no voting emojis configured')
        scan = await inventory.inspect_sources(target, caller)
        async with ccboard.get_lock(target.entry.message_id):
            await inventory.validate_locked(target, caller)
            return await _finish(scan, dry_run=dry_run, refresh=refresh)
    except inventory.SourceError as exc:
        details = {}
        if refresh:
            logger.info(f'stars: find stopped at {type(exc).__name__} ({exc.reason})')
            try:
                async with asyncio.timeout(5):
                    board = await inventory.verified_board_link(caller, link)
            except (inventory.SourceError, TimeoutError):
                board = None
            if board:
                details['link'] = board
        return PassResult(kind='reconcile_entry', dry_run=dry_run, summary='source unavailable or changed', details=details, user_error=exc.feedback)
