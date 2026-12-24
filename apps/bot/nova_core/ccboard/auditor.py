# SPDX-License-Identifier: Apache-2.0
"""nova_core.ccboard.auditor | discovery / reconciliation / orphan-cleanup task.

design notes (see docs/features/ccboard.md for the full correctness invariants):
  * every mutating pass takes ccboard.get_lock(message_id) just like the
    watcher and manager
  * any bot-initiated reaction removal goes through the watcher's
    _safe_remove_reaction helper so _pending_bot_removals echo-suppression
    keeps working
  * dry_run=True is the default for any pass that mutates discord state
"""

import hashlib
import json
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import discord
import structlog

from nova_core import ccboard
from nova_core.ccboard.documents import ReactionDocument
from nova_core.client import intake
from nova_core.client.core import config
from nova_core.config import GuildCCBoard, GuildConfig, UnauthorizedGuild
from nova_core.tasks.base import BaseTask


logger = structlog.stdlib.get_logger(__name__)


# --- result type ---


@dataclass
class PassResult:
    """structured result for a single auditor pass invocation.

    callers (slash commands, future scheduled invocations) inspect `mutated`
    and `summary` to format a user-facing response. `details` carries
    per-pass extra fields (counters, sample ids).
    """

    kind: str
    dry_run: bool
    mutated: bool = False
    summary: str = 'stub'
    details: dict = field(default_factory=dict)
    user_error: str | None = None


# --- internal helpers ---


def _credited_author_id(entry) -> int:
    return entry.effective_author_id if entry.effective_author_id is not None else entry.author_id


def _get_bot():
    """lazy import of the bot singleton; extracted so tests can monkeypatch it."""
    from nova_core.client.core import bot

    return bot


def _duplicate_targets(rows: dict[int, dict], guild_id: int, bot_id: int) -> dict[int, int]:
    """map nested entries to their parent, preferring saved links over rendered headers."""
    from nova_core.ccboard.watcher import board_header_target

    owners = {}
    for original, row in rows.items():
        for output in [row.get('starboard_message_id'), *row.get('display_message_ids', [])]:
            if output in rows and output != original:
                owners[output] = original
    for message_id, row in rows.items():
        if message_id in owners or row['author_id'] != bot_id:
            continue
        snapshot = row.get('snapshot', {})
        target = snapshot.get('refs', {}).get('starboard_post')
        if target is None:
            link = board_header_target(snapshot.get('content', {}).get('text', ''), guild_id, bot_id, bot_id)
            if link and rows.get(link[1], {}).get('channel_id') == link[0]:
                target = link[1]
        if target in rows and target != message_id:
            owners[message_id] = target
    return owners


def duplicate_votes(cfg: GuildCCBoard, author: int, original: dict[int, int], duplicate: dict[int, int]) -> dict:
    """compare active votes per person without changing either set of stored reactions."""
    existing = cfg.counted_votes(original, author)
    incoming = cfg.counted_votes(duplicate, author)
    return {
        'additional': {str(user): points for user, points in incoming.items() if user not in existing},
        'conflicts': {str(user): {'original': existing[user], 'duplicate': points} for user, points in incoming.items() if user in existing and points != existing[user]},
        'overlap': sum(existing.get(user) == points for user, points in incoming.items()),
        'ignored': len(duplicate) - len(incoming),
    }


@dataclass
class DuplicateReview:
    rows: dict[int, dict]
    parents: dict[int, int]
    votes: dict[int, dict[int, int]]
    revision: str


async def review_duplicates(guild: GuildConfig, bot_id: int) -> DuplicateReview:
    from nova_core.ccboard import migration

    rows = await migration._get_entry_repo().duplicate_audit_rows(guild.id)
    parents = _duplicate_targets(rows, guild.id, bot_id)
    votes = await migration._get_reaction_repo().guild_votes(guild.id) if parents else {}
    cfg = guild.ccboard
    reviewed = {key: (rows[key], votes.get(key, {})) for key in parents.keys() | set(parents.values())}
    data = (guild.id, bot_id, cfg.channel_id, cfg.account_links, cfg.emojis, cfg.super_bonus, cfg.migration_exclusions, parents, reviewed)
    revision = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    return DuplicateReview(rows, parents, votes, revision)


async def duplicate_report(guild: GuildConfig, bot_id: int) -> dict:
    """inspect stored entries only, including unposted and multi-level duplicates."""
    from nova_core.client.util import format_message_link

    review = await review_duplicates(guild, bot_id)
    rows, parents, votes = review.rows, review.parents, review.votes
    duplicates = []
    for message_id in sorted(parents):
        root = message_id
        visited = set()
        while root in parents and root not in visited:
            visited.add(root)
            root = parents[root]
        source = rows[message_id]
        post = source.get('starboard_message_id')
        original = rows[root]
        author = original.get('effective_author_id') or original['author_id']
        duplicates.append({
            'source': format_message_link(guild.id, source['channel_id'], message_id),
            'post': format_message_link(guild.id, guild.ccboard.channel_id, post) if post else None,
            'original': None if root in visited else format_message_link(guild.id, original['channel_id'], root),
            'votes': None if root in visited else duplicate_votes(guild.ccboard, author, votes.get(root, {}), votes.get(message_id, {})),
        })
    return {'duplicates': duplicates, 'revision': review.revision}


async def _fetch_discord_message(guild_id: int, channel_id: int, message_id: int) -> discord.Message | None:
    """fetch one discord message; return None on any expected failure mode."""
    from nova_core.client.core import bot

    try:
        channel = bot.get_channel(channel_id)
        if channel is None:
            channel = await bot.fetch_channel(channel_id)
    except (discord.NotFound, discord.Forbidden, discord.HTTPException) as err:
        logger.debug(f'ccboard auditor: channel {channel_id} unavailable for guild {guild_id}: {err}')
        return None
    if not isinstance(channel, discord.abc.Messageable) or not intake.allows_channel(guild_id, channel):
        return None
    try:
        message = await channel.fetch_message(message_id)
        return message if intake.allows_message(guild_id, message) else None
    except (discord.NotFound, discord.Forbidden, discord.HTTPException) as err:
        logger.debug(f'ccboard auditor: discord fetch failed for {message_id} in guild {guild_id}: {err}')
        return None


@dataclass
class _LiveReaction:
    """one user/emoji pair seen on discord during reconcile."""

    user_id: int
    emoji_str: str
    is_super: bool
    is_bot_reactor: bool


async def collect_live_reactions(
    discord_msg: discord.Message,
    *,
    configured_emojis: set[str],
) -> tuple[list[_LiveReaction], bool]:
    """walk one message's discord reactions and collect user/emoji rows.

    returns (rows, partial). `partial` is True if any reaction.users()
    iteration failed; callers should skip the remove-side of the diff in
    partial mode to avoid wiping real votes from incomplete data.

    one-vote enforcement is NOT applied here - caller resolves it after
    deciding which rows to keep (self/bot policy, etc).
    """
    rows: list[_LiveReaction] = []
    partial = False
    for reaction in discord_msg.reactions:
        emoji = str(reaction.emoji)
        if emoji not in configured_emojis:
            continue
        counts = reaction.count_details
        # a single emoji can have both kinds of voter. prefer the super vote on overlap
        kinds = []
        if counts.burst:
            kinds.append(discord.ReactionType.burst)
        if counts.normal or not counts.burst:
            kinds.append(discord.ReactionType.normal)
        for kind in kinds:
            try:
                async for user in reaction.users(type=kind):
                    rows.append(_LiveReaction(user_id=user.id, emoji_str=emoji, is_super=kind == discord.ReactionType.burst, is_bot_reactor=user.bot))
            except Exception:
                logger.warning(f'ccboard: incomplete reaction list for {emoji} on {discord_msg.id} type={kind.name}', exc_info=True)
                partial = True
    return rows, partial


def _resolve_one_vote(rows: list[_LiveReaction]) -> dict[int, _LiveReaction]:
    """apply one-vote-per-message: per user, keep the first emoji seen.

    matches the watcher's `_backfill_existing_reactions` policy so reconcile
    converges to the same state the watcher would produce.
    """
    seen: dict[int, _LiveReaction] = {}
    for row in rows:
        seen.setdefault(row.user_id, row)
    return seen


@dataclass
class _ReconcileDiff:
    """structured per-user diff between live discord and the database."""

    # users in live but absent from db (or in db but soft-deleted) - would create new
    to_add: list[_LiveReaction] = field(default_factory=list)
    # users in both, but the live emoji or super flag differs from the db record
    to_replace: list[tuple[_LiveReaction, ReactionDocument]] = field(default_factory=list)
    # users in db active state but missing from live - would soft-delete
    to_remove: list[ReactionDocument] = field(default_factory=list)
    # invalid live rows (bot reactor, self-reaction); would auto-remove from discord
    to_strip_from_discord: list[_LiveReaction] = field(default_factory=list)
    # users with multiple live rows; the extras would be auto-removed from discord
    to_strip_extras: list[_LiveReaction] = field(default_factory=list)
    # users in both with matching emoji+super, but the db record's freshness predates
    # cfg.weights_updated_at - re-snapshot point_value with current weights and stamp last_recounted_at
    to_recount: list[ReactionDocument] = field(default_factory=list)
    # users in both with matching emoji+super - no change needed (counted, not enumerated)
    matching_count: int = 0

    @property
    def has_changes(self) -> bool:
        return any((self.to_add, self.to_replace, self.to_remove, self.to_recount, self.to_strip_from_discord, self.to_strip_extras))


def _is_stale(db_row: ReactionDocument, weights_updated_at: int) -> bool:
    """staleness predicate.

    a record is stale when its last point_value snapshot predates the most recent
    config weight change. None last_recounted_at falls back to reacted_at - the
    record was snapshotted at reaction time and never re-snapshotted.
    weights_updated_at == 0 short-circuits to "never stale" so guilds that have
    not changed weights since the field was added pay no recount cost.
    """
    if weights_updated_at <= 0:
        return False
    effective = db_row.last_recounted_at if db_row.last_recounted_at is not None else db_row.reacted_at
    return effective < weights_updated_at


def _classify_existing_match(
    diff: _ReconcileDiff,
    *,
    live_row: _LiveReaction,
    db_row: ReactionDocument,
    weights_updated_at: int,
) -> None:
    """one user is in both live and db: place them in to_replace, to_recount, or matching."""
    if db_row.emoji_str == live_row.emoji_str and db_row.is_super == live_row.is_super:
        if _is_stale(db_row, weights_updated_at):
            diff.to_recount.append(db_row)
        else:
            diff.matching_count += 1
        return
    diff.to_replace.append((live_row, db_row))


def _compute_diff(
    *,
    live_rows: list[_LiveReaction],
    db_active: dict[int, ReactionDocument],
    credited_author_id: int,
    partial: bool,
    weights_updated_at: int = 0,
    cfg: GuildCCBoard | None = None,
) -> _ReconcileDiff:
    """pure function: compare live discord state to db state.

    callers in dry-run mode use the diff to render a summary. callers in
    apply mode use the diff as the mutation plan. partial=True suppresses
    `to_remove` so missing-from-live records (which might be missing only
    because pagination failed) are not soft-deleted.

    weights_updated_at drives the recount staleness predicate. matching records whose effective freshness predates this
    timestamp move from `matching_count` to `to_recount` so the apply path
    re-snapshots `point_value`.
    """
    diff = _ReconcileDiff()

    # one-vote enforcement: first emoji seen per user wins
    primary_per_user = _resolve_one_vote(live_rows)

    # extras (multiple live rows for one user, after the first)
    primary_keys: set[tuple[int, str, bool]] = {(r.user_id, r.emoji_str, r.is_super) for r in primary_per_user.values()}
    for row in live_rows:
        if (row.user_id, row.emoji_str, row.is_super) not in primary_keys:
            diff.to_strip_extras.append(row)

    # self/bot rows in the primary set get stripped, not added
    valid_live: dict[int, _LiveReaction] = {}
    for user_id, row in primary_per_user.items():
        self_vote = cfg.primary_account(user_id) == cfg.primary_account(credited_author_id) if cfg else user_id == credited_author_id
        if row.is_bot_reactor or self_vote:
            diff.to_strip_from_discord.append(row)
        else:
            valid_live[user_id] = row

    # diff per user: add (new), or hand off to _classify_existing_match
    for user_id, live_row in valid_live.items():
        db_row = db_active.get(user_id)
        if db_row is None:
            diff.to_add.append(live_row)
            continue
        _classify_existing_match(diff, live_row=live_row, db_row=db_row, weights_updated_at=weights_updated_at)

    # remove side - only when not partial
    if not partial:
        for user_id, db_row in db_active.items():
            if user_id not in valid_live:
                diff.to_remove.append(db_row)

    return diff


def _summarize_diff(diff: _ReconcileDiff, *, partial: bool, dry_run: bool, message_id: int) -> str:
    """compact one-line summary for admin commands and logs."""
    parts = [
        f'msg={message_id}',
        f'add={len(diff.to_add)}',
        f'replace={len(diff.to_replace)}',
        f'remove={len(diff.to_remove)}',
        f'recount={len(diff.to_recount)}',
        f'match={diff.matching_count}',
        f'strip_invalid={len(diff.to_strip_from_discord)}',
        f'strip_extras={len(diff.to_strip_extras)}',
    ]
    if partial:
        parts.append('PARTIAL(removes suppressed)')
    parts.append('dry_run' if dry_run else 'APPLIED' if diff.has_changes else 'unchanged')
    return ' '.join(parts)


def _diff_details(diff: _ReconcileDiff, *, partial: bool) -> dict:
    """structured details suitable for logs and PassResult.details."""
    return {
        'add': len(diff.to_add),
        'replace': len(diff.to_replace),
        'remove': len(diff.to_remove),
        'recount': len(diff.to_recount),
        'match': diff.matching_count,
        'strip_invalid': len(diff.to_strip_from_discord),
        'strip_extras': len(diff.to_strip_extras),
        'partial': partial,
    }


# --- apply ---


async def _apply_diff(
    *,
    diff: _ReconcileDiff,
    entry,
    cfg,
    now: int,
) -> None:
    """mutate db and discord per the diff. caller already holds the per-message lock.

    add/replace upserts the new ReactionDocument with the live emoji's
    *current* config weight (point_value snapshot). source_message_id and
    source_channel_id mirror the entry's location since reconcile observes
    the original message; redirect-source records (board posts, /stars
    displays) are handled by the watcher path.
    """
    from nova_core.ccboard.watcher import _safe_remove_reaction

    reaction_repo = ccboard._reaction_repo
    if reaction_repo is None:
        raise RuntimeError('ccboard reaction repo not initialized')

    # adds
    for live in diff.to_add:
        point_value = cfg.reaction_points(live.emoji_str, is_super=live.is_super)
        await reaction_repo.upsert_active(
            ReactionDocument(
                message_id=entry.message_id,
                user_id=live.user_id,
                guild_id=entry.guild_id,
                author_id=entry.author_id,
                emoji_str=live.emoji_str,
                is_super=live.is_super,
                point_value=point_value,
                reacted_at=now,
                removed=False,
                removed_at=None,
                source_message_id=entry.message_id,
                source_channel_id=entry.channel_id,
            )
        )

    # replaces - soft-delete old, upsert new under the unique (message, user) key
    for live, db_row in diff.to_replace:
        await reaction_repo.soft_delete(entry.message_id, db_row.user_id, expected_emoji=db_row.emoji_str, now=now)
        point_value = cfg.reaction_points(live.emoji_str, is_super=live.is_super)
        await reaction_repo.upsert_active(
            ReactionDocument(
                message_id=entry.message_id,
                user_id=live.user_id,
                guild_id=entry.guild_id,
                author_id=entry.author_id,
                emoji_str=live.emoji_str,
                is_super=live.is_super,
                point_value=point_value,
                reacted_at=now,
                removed=False,
                removed_at=None,
                source_message_id=entry.message_id,
                source_channel_id=entry.channel_id,
            )
        )

    # soft-deletes (only present when partial=False per _compute_diff)
    for db_row in diff.to_remove:
        await reaction_repo.soft_delete(entry.message_id, db_row.user_id, expected_emoji=db_row.emoji_str, now=now)

    # recounts - same emoji/is_super as the existing record, fresh point_value from current cfg,
    # last_recounted_at stamped to now. structurally a soft-delete + upsert under the same
    # (message, user) unique key, identical to the replace bucket but without changing emoji.
    for db_row in diff.to_recount:
        new_point_value = cfg.reaction_points(db_row.emoji_str, is_super=db_row.is_super)
        await reaction_repo.soft_delete(entry.message_id, db_row.user_id, expected_emoji=db_row.emoji_str, now=now)
        await reaction_repo.upsert_active(
            ReactionDocument(
                message_id=entry.message_id,
                user_id=db_row.user_id,
                guild_id=entry.guild_id,
                author_id=entry.author_id,
                emoji_str=db_row.emoji_str,
                is_super=db_row.is_super,
                point_value=new_point_value,
                reacted_at=db_row.reacted_at,
                removed=False,
                removed_at=None,
                source_message_id=db_row.source_message_id,
                source_channel_id=db_row.source_channel_id,
                last_recounted_at=now,
            )
        )

    # discord-side strips: invalid live rows (bot/self) and one-vote extras
    for live in diff.to_strip_from_discord:
        await _safe_remove_reaction(entry.channel_id, entry.message_id, live.user_id, live.emoji_str)
    for live in diff.to_strip_extras:
        await _safe_remove_reaction(entry.channel_id, entry.message_id, live.user_id, live.emoji_str)


# --- task ---


class AuditorTask(BaseTask):
    """auditor for ccboard drift between live discord state and the database.

    registered in the scheduler with `interval=None` so it never fires on a
    timer; every pass is invoked from a slash command.
    """

    name: str = 'CCBoardAuditor'
    interval: timedelta | None = None
    run_immediately: bool = False

    async def on_start(self) -> None:
        await config.wait_for_ready()

    async def run(self) -> None:
        # interval is None and run_immediately is False; the scheduler should not
        # call run() at all today. log and return so a misconfiguration is
        # visible rather than silent.
        logger.debug('ccboard auditor: run() called with no schedule; this is a stub')

    async def reconcile_entry(self, guild_id: int, message_id: int, *, dry_run: bool = True) -> PassResult:  # noqa: PLR0911 - branchy validation chain returns early on each missing precondition
        """diff one entry's reactions against live discord; optionally apply.

        always takes the per-message lock. dry_run=True (the default)
        computes the diff and returns it without mutating anything. partial
        discord pagination degrades to add+replace-only so phantom-vote
        wipeouts are impossible from incomplete data.
        """
        if ccboard._entry_repo is None or ccboard._reaction_repo is None:
            return PassResult(kind='reconcile_entry', dry_run=dry_run, summary='Failed: ccboard repos not initialized', user_error='ccboard is still starting up')

        try:
            guild_cfg = config.guild(guild_id)
        except UnauthorizedGuild:
            return PassResult(kind='reconcile_entry', dry_run=dry_run, summary=f'Failed: guild {guild_id} unauthorized', user_error='ccboard is unavailable on this server')
        cfg = guild_cfg.ccboard
        if not cfg.enabled:
            return PassResult(kind='reconcile_entry', dry_run=dry_run, summary='Failed: ccboard disabled for this guild', user_error='ccboard is disabled on this server')
        if not cfg.emojis:
            return PassResult(kind='reconcile_entry', dry_run=dry_run, summary='Failed: ccboard.emojis is empty; configure weights first', user_error='ccboard has no voting emojis configured')

        entry = await ccboard._entry_repo.get(message_id)
        if entry is None or entry.guild_id != guild_id:
            return PassResult(kind='reconcile_entry', dry_run=dry_run, summary=f'Failed: no ccboard entry for message {message_id}', user_error="ccboard isn't tracking that message")

        lock = ccboard.get_lock(message_id)
        async with lock:
            discord_msg = await _fetch_discord_message(entry.guild_id, entry.channel_id, entry.message_id)
            if discord_msg is None:
                return PassResult(
                    kind='reconcile_entry',
                    dry_run=dry_run,
                    summary=f'Failed: discord message {message_id} unavailable',
                    user_error="I couldn't read the original message",
                )

            configured = set(cfg.emojis)
            live_rows, partial = await collect_live_reactions(discord_msg, configured_emojis=configured)
            db_active_list = await ccboard._reaction_repo.list_for_message(entry.message_id, include_removed=False)
            db_active: dict[int, ReactionDocument] = {row.user_id: row for row in db_active_list}

            credited = _credited_author_id(entry)
            diff = _compute_diff(
                live_rows=live_rows,
                db_active=db_active,
                credited_author_id=credited,
                partial=partial,
                weights_updated_at=cfg.weights_updated_at,
                cfg=cfg,
            )
            details = _diff_details(diff, partial=partial)

            if dry_run or not diff.has_changes:
                summary = _summarize_diff(diff, partial=partial, dry_run=dry_run, message_id=message_id)
                logger.info(f'ccboard auditor: reconcile_entry guild={guild_id} {summary}')
                return PassResult(kind='reconcile_entry', dry_run=dry_run, mutated=False, summary=summary, details=details)

            now = int(time.time())
            await _apply_diff(diff=diff, entry=entry, cfg=cfg, now=now)
            if cfg.account_links:
                net, positive = await ccboard._reaction_repo.linked_points(entry, cfg)
                await ccboard._entry_repo.set_points(entry.message_id, net_points=net, positive_points=positive, linked_score=True)
            else:
                net, positive = await ccboard._reaction_repo.aggregate_points(entry.message_id)
                await ccboard._entry_repo.set_points(entry.message_id, net_points=net, positive_points=positive)
            await ccboard._entry_repo.mark_dirty(entry.message_id, last_reaction_at=now)
            summary = _summarize_diff(diff, partial=partial, dry_run=False, message_id=message_id)
            logger.info(f'ccboard auditor: reconcile_entry applied guild={guild_id} {summary}')
            return PassResult(kind='reconcile_entry', dry_run=False, mutated=True, summary=summary, details=details)

    async def reconcile_guild(self, guild_id: int, *, dry_run: bool = True) -> PassResult:
        """reconcile every entry in a guild.

        calls reconcile_entry per entry under a 90s per-guild time budget.
        guild-wide recount is inherited free - reconcile_entry already
        consults cfg.weights_updated_at via the staleness predicate in
        _compute_diff, so a weights bump before running this will
        re-snapshot every stale active record automatically.
        """
        if ccboard._entry_repo is None or ccboard._reaction_repo is None:
            return PassResult(kind='reconcile_guild', dry_run=dry_run, summary='Failed: ccboard repos not initialized')
        try:
            guild_cfg = config.guild(guild_id)
        except UnauthorizedGuild:
            return PassResult(kind='reconcile_guild', dry_run=dry_run, summary=f'Failed: guild {guild_id} unauthorized')
        cfg = guild_cfg.ccboard
        if not cfg.enabled:
            return PassResult(kind='reconcile_guild', dry_run=dry_run, summary='Failed: ccboard disabled for this guild')
        if not cfg.emojis:
            return PassResult(kind='reconcile_guild', dry_run=dry_run, summary='Failed: ccboard.emojis is empty; configure weights first')

        entries = await ccboard._entry_repo.all_for_guild(guild_id)
        if not entries:
            return PassResult(kind='reconcile_guild', dry_run=dry_run, summary=f'guild={guild_id} no entries found')

        _BUDGET_SECONDS = 90.0
        start = time.monotonic()
        processed = mutated_count = skipped = 0

        for entry in entries:
            if time.monotonic() - start >= _BUDGET_SECONDS:
                skipped = len(entries) - processed
                logger.info(f'ccboard auditor: reconcile_guild budget {_BUDGET_SECONDS}s exhausted after {processed}/{len(entries)} guild={guild_id}')
                break
            result = await self.reconcile_entry(guild_id, entry.message_id, dry_run=dry_run)
            processed += 1
            if result.mutated:
                mutated_count += 1

        elapsed = time.monotonic() - start
        mode = 'dry_run' if dry_run else 'applied'
        extra = ' (budget exhausted - re-run to continue)' if skipped else ''
        summary = f'guild={guild_id} processed={processed}/{len(entries)} mutated={mutated_count} skipped={skipped} elapsed={elapsed:.1f}s [{mode}]{extra}'
        logger.info(f'ccboard auditor: reconcile_guild {summary}')
        return PassResult(
            kind='reconcile_guild',
            dry_run=dry_run,
            mutated=mutated_count > 0,
            summary=summary,
            details={'processed': processed, 'total': len(entries), 'mutated': mutated_count, 'skipped': skipped, 'elapsed_s': round(elapsed, 1)},
        )

    async def recount_entry(self, guild_id: int, message_id: int, *, dry_run: bool = True) -> PassResult:
        """thin wrapper around `reconcile_entry`.

        recount is no longer a separate codepath. `reconcile_entry` always
        consults `cfg.weights_updated_at`, and stale records (those whose
        `(last_recounted_at or reacted_at) < cfg.weights_updated_at`) flow
        through the `to_recount` bucket inside the existing diff. callers
        that only care about recount semantics can call this method instead
        of `reconcile_entry`; the only difference is the `kind` tag on the
        returned `PassResult`, which keeps the slash-command response
        readable.
        """
        result = await self.reconcile_entry(guild_id, message_id, dry_run=dry_run)
        return PassResult(
            kind='recount_entry',
            dry_run=result.dry_run,
            mutated=result.mutated,
            summary=result.summary,
            details=result.details,
        )

    async def discover_page(self, guild: GuildConfig, channel_id: int, *, after: int, before: int, dry_run: bool, stats: dict[str, int]) -> int | None:
        """scan one history page, returning the exclusive cursor for the next page."""
        from nova_core.ccboard import migration
        from nova_core.ccboard.watcher import _ensure_entry, _recompute_and_mark, is_board_output

        bot = _get_bot()
        cfg = guild.ccboard
        entries = migration._get_entry_repo()
        page_size = 100
        try:
            channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
            if not isinstance(channel, discord.abc.Messageable) or not intake.allows_channel(guild.id, channel):
                stats['skipped_channels'] += 1
                return None
            history = channel.history(limit=page_size, after=discord.Object(id=after), before=discord.Object(id=before), oldest_first=True)
            messages = [message async for message in history]
        except (discord.NotFound, discord.Forbidden):
            logger.warning(f'[{guild!s}] ccboard recovery skipped inaccessible channel {channel_id}', exc_info=True)
            stats['skipped_channels'] += 1
            return None

        stats['messages'] += len(messages)
        for message in messages:
            if not intake.allows_message(guild.id, message):
                continue
            if cfg.is_excluded(message.id) or not any(str(reaction.emoji) in cfg.emojis for reaction in message.reactions):
                continue
            stats['scanned'] += 1
            async with ccboard.get_lock(message.id):
                if await entries.get(message.id) is not None:
                    continue
                if await is_board_output(guild.id, message.id, message.author.id, message.content):
                    stats['skipped_displays'] = stats.get('skipped_displays', 0) + 1
                    continue
                stats['untracked'] += 1
                logger.info(f'[{guild!s}] ccboard recovery found untracked message {message.id} in channel {channel_id}')
                if dry_run:
                    stats['would_create'] += 1
                    continue
                migration._check_board_settings(guild)
                now = int(time.time())
                entry = await _ensure_entry(
                    real_message_id=message.id,
                    real_channel_id=channel_id,
                    guild_id=guild.id,
                    cfg=cfg,
                    skip_user=0,
                    skip_emoji='',
                    now=now,
                )
                if entry is None:
                    stats['unavailable'] += 1
                    continue
                await _recompute_and_mark(message.id, now=now, cfg=cfg)
                stats['created'] += 1

        return messages[-1].id if len(messages) == page_size else None

    async def cleanup_orphans(self, guild_id: int, *, dry_run: bool = True, grace_days: int = 7) -> PassResult:  # noqa: PLR0911, PLR0912 - channel-scan with per-precondition early returns and per-failure-mode error branches
        """scan the ccboard channel for bot-authored posts with no DB twin.

        only considers posts older than `grace_days` so freshly-created posts
        whose entry write failed are not deleted before the manager retries.
        dry_run=True (the default) lists candidates without deleting anything.
        every deletion is logged individually regardless of dry_run.
        """
        if ccboard._entry_repo is None or ccboard._reaction_repo is None:
            return PassResult(kind='cleanup_orphans', dry_run=dry_run, summary='Failed: ccboard repos not initialized')
        try:
            guild_cfg = config.guild(guild_id)
        except UnauthorizedGuild:
            return PassResult(kind='cleanup_orphans', dry_run=dry_run, summary=f'Failed: guild {guild_id} unauthorized')
        cfg = guild_cfg.ccboard
        if not cfg.enabled:
            return PassResult(kind='cleanup_orphans', dry_run=dry_run, summary='Failed: ccboard disabled for this guild')
        if not cfg.channel_id:
            return PassResult(kind='cleanup_orphans', dry_run=dry_run, summary='Failed: ccboard.channel_id not configured; cannot scan for orphan posts')

        bot = _get_bot()
        try:
            channel = bot.get_channel(cfg.channel_id)
            if channel is None:
                channel = await bot.fetch_channel(cfg.channel_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException) as err:
            return PassResult(kind='cleanup_orphans', dry_run=dry_run, summary=f'Failed: ccboard channel {cfg.channel_id} unavailable: {err}')
        if not isinstance(channel, discord.abc.Messageable):
            return PassResult(kind='cleanup_orphans', dry_run=dry_run, summary=f'Failed: ccboard channel {cfg.channel_id} is not a text channel')

        cutoff = datetime.now(tz=UTC) - timedelta(days=grace_days)
        bot_id = bot.user.id

        _BUDGET_SECONDS = 90.0
        start = time.monotonic()
        scanned = candidates = deleted = 0
        budget_exhausted = False

        try:
            async for message in channel.history(limit=None, before=cutoff, oldest_first=False):
                if time.monotonic() - start >= _BUDGET_SECONDS:
                    budget_exhausted = True
                    break
                if message.author.id != bot_id or cfg.is_excluded(message.id):
                    continue
                scanned += 1
                entry = await ccboard._entry_repo.get_by_starboard_message(message.id)
                if entry is not None:
                    continue
                candidates += 1
                age_days = (datetime.now(tz=UTC) - message.created_at).days
                logger.info(f'ccboard auditor: cleanup_orphans orphan post={message.id} age={age_days}d guild={guild_id}')
                if not dry_run:
                    try:
                        await message.delete()
                        deleted += 1
                        logger.info(f'ccboard auditor: cleanup_orphans deleted orphan post={message.id} age={age_days}d guild={guild_id}')
                    except (discord.NotFound, discord.Forbidden, discord.HTTPException) as err:
                        logger.warning(f'ccboard auditor: cleanup_orphans failed to delete post={message.id}: {err}')
        except discord.Forbidden as err:
            return PassResult(kind='cleanup_orphans', dry_run=dry_run, summary=f'Failed: cannot read ccboard channel {cfg.channel_id}: {err}')
        except discord.HTTPException as err:
            return PassResult(kind='cleanup_orphans', dry_run=dry_run, summary=f'Failed: HTTP error reading ccboard channel {cfg.channel_id}: {err}')

        elapsed = time.monotonic() - start
        mode = 'dry_run' if dry_run else 'applied'
        extra = ' (budget exhausted - re-run to continue)' if budget_exhausted else ''
        action = 'would_delete' if dry_run else 'deleted'
        summary = f'guild={guild_id} scanned={scanned} orphans={candidates} {action}={deleted} grace={grace_days}d elapsed={elapsed:.1f}s [{mode}]{extra}'
        logger.info(f'ccboard auditor: cleanup_orphans {summary}')
        return PassResult(
            kind='cleanup_orphans',
            dry_run=dry_run,
            mutated=deleted > 0,
            summary=summary,
            details={'scanned': scanned, 'orphans': candidates, 'deleted': deleted, 'elapsed_s': round(elapsed, 1), 'budget_exhausted': budget_exhausted},
        )


# singleton instance for registration
auditor_task = AuditorTask()


logger.info('registered: ccboard auditor')
