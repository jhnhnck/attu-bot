# SPDX-License-Identifier: Apache-2.0
"""nova_core.ccboard.overrides | reviewed corrections to an in-memory conversion plan."""

from collections import defaultdict

from attu_models import MessageDocument
from attu_models.documents import BoardOverride, VoteOverride
from attu_models.repositories import MessageRepository
from nova_core.client.util import format_message_link
from nova_core.config import GuildCCBoard
from nova_core.starboard.documents import StarredMessageDocument


class ConversionBlockedError(Exception):
    """operator-visible migration precondition."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class CorrectedEntry(StarredMessageDocument):
    """pin corrected snapshots for the copy and its resume fingerprint."""

    original: MessageDocument | None = None
    reply: MessageDocument | None = None
    replace_reply: bool = False


async def _stored(repo: MessageRepository, guild_id: int, message_id: int) -> MessageDocument:
    doc = await repo.get(message_id)
    if doc is None or doc.guild_id != guild_id or doc.message_id != message_id:
        raise ConversionBlockedError('override target missing from stored guild messages')
    return doc


async def _correct_references(row: CorrectedEntry, change: BoardOverride, cfg: GuildCCBoard, repo: MessageRepository, reserved: set[int]) -> None:
    if 'original_id' in change:
        target = int(change['original_id'])
        if target in reserved or cfg.is_excluded(target):
            raise ConversionBlockedError('corrected original already in use or excluded, review the merge target')
        reserved.add(target)
        row.original = await _stored(repo, row.guild_id, target)
        row.message_id = target
        row.channel_id = row.original.channel_id
        row.author_id = row.original.author.id
        row.source_deleted = row.original.deleted

    if 'reply_to' in change:
        row.original = row.original or await _stored(repo, row.guild_id, row.message_id)
        target = int(change['reply_to']) if change['reply_to'] else None
        if target is not None:
            if target == row.message_id or cfg.is_excluded(target) or row.original.content.forwarded or str(row.message_id) in cfg.standalone_bot_posts:
                raise ConversionBlockedError('invalid reply override for this original')
            row.reply = await _stored(repo, row.guild_id, target)
        row.original = row.original.model_copy(deep=True)
        row.original.refs.reply_to = target
        row.replace_reply = True

    if 'post_id' in change:
        post_id = int(change['post_id']) if change['post_id'] else None
        if post_id is not None:
            if post_id in reserved or cfg.is_excluded(post_id):
                raise ConversionBlockedError('corrected board post already in use or excluded')
            post = await _stored(repo, row.guild_id, post_id)
            if post.channel_id != cfg.channel_id or not post.author.bot or post.deleted:
                raise ConversionBlockedError('expected a stored bot post in the board channel')
            jump = format_message_link(row.guild_id, row.channel_id, row.message_id)
            if not post.content.text.strip().endswith(f' | {jump}'):
                raise ConversionBlockedError('corrected board post does not link to the original')
            reserved.add(post_id)
        row.starboard_message_id = post_id
        row.reply_created = False


def legacy_votes(starred: StarredMessageDocument, cfg: GuildCCBoard) -> tuple[dict[int, tuple[str, int, bool]], int, int]:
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


def _ballots(row: StarredMessageDocument, cfg: GuildCCBoard, stats: dict[str, int]) -> dict[int, tuple[str, bool]]:
    votes, skipped, collapsed = legacy_votes(row, cfg)
    if skipped:
        raise ConversionBlockedError('configure all legacy emoji weights before correcting votes')
    stats['collapsed_votes'] += collapsed
    return {user: (emoji, burst) for user, (emoji, _, burst) in votes.items()}


def _combine_votes(row: CorrectedEntry, sources: list[StarredMessageDocument], edits: dict[str, VoteOverride | None], cfg: GuildCCBoard, stats: dict[str, int]) -> None:
    ballots = _ballots(row, cfg, stats)
    for source in sources:
        for user, vote in _ballots(source, cfg, stats).items():
            if user in ballots:
                if ballots[user] != vote and str(user) not in edits:
                    raise ConversionBlockedError('conflicting merge votes, specify the voter on the retained entry')
                stats['merge_overlap_votes'] += 1
            else:
                ballots[user] = vote

    for account, edit in edits.items():
        user = int(account)
        if edit is None:
            if ballots.pop(user, None) is None:
                raise ConversionBlockedError('vote selected for removal is missing')
            stats['removed_votes'] += 1
        else:
            if edit['emoji'] not in cfg.emojis:
                raise ConversionBlockedError('configure the override emoji weight before converting')
            stats['replaced_votes' if user in ballots else 'added_votes'] += 1
            ballots[user] = (edit['emoji'], edit.get('is_super', False))

    row.reactions = {}
    row.super_reactions = {}
    for user, (emoji, burst) in sorted(ballots.items()):
        groups = row.super_reactions if burst else row.reactions
        groups.setdefault(emoji, []).append(user)
    row.total_reactions = len(ballots)


def _check_source_posts(changes: dict[str, BoardOverride], rows: dict[str, StarredMessageDocument], cfg: GuildCCBoard) -> None:
    conflicts = []
    for key, change in changes.items():
        row = rows.get(key)
        if not row or cfg.is_excluded(row.message_id):
            raise ConversionBlockedError(f'override source missing or excluded: {key}')
        post = str(row.starboard_message_id) if row.starboard_message_id else None
        expected = change['expected_post_id']
        if post == expected:
            continue
        original = format_message_link(row.guild_id, row.channel_id, row.message_id)
        current = format_message_link(row.guild_id, cfg.channel_id, int(post)) if post and cfg.channel_id else post or 'unlinked'
        conflicts.append(f'original {original} expected {expected or "unlinked"}, found {current}')
    if conflicts:
        raise ConversionBlockedError('override source post changed, review before converting\n' + '\n'.join(conflicts))


async def apply_overrides(rows: list[StarredMessageDocument], cfg: GuildCCBoard, repo: MessageRepository, stats: dict[str, int]) -> list[StarredMessageDocument]:
    """validate all references before any destination write, regardless of source order."""
    changes = cfg.migration_overrides
    if not changes:
        return rows
    by_id = {str(row.message_id): row for row in rows}
    reserved = {row.message_id for row in rows} | {row.starboard_message_id for row in rows if row.starboard_message_id}
    _check_source_posts(changes, by_id, cfg)
    merged = defaultdict(list)
    for key, change in changes.items():
        row = by_id[key]
        if 'merge_into' in change:
            target = change['merge_into']
            if row.starboard_message_id or target not in by_id or 'merge_into' in changes.get(target, {}):
                raise ConversionBlockedError('merge an unlinked duplicate directly into a retained original')
            merged[target].append(row)
            stats['merged_entries'] += 1

    result = []
    for key, row in by_id.items():
        change = changes.get(key)
        if change and 'merge_into' in change:
            continue
        if not change and key not in merged:
            result.append(row)
            continue
        corrected = CorrectedEntry.model_validate(row.model_dump())
        if change:
            await _correct_references(corrected, change, cfg, repo, reserved)
        edits = change.get('votes', {}) if change else {}
        if edits or key in merged:
            _combine_votes(corrected, merged[key], edits, cfg, stats)
        result.append(corrected)
    stats['overridden_entries'] = len(changes)
    return result
