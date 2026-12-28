# SPDX-License-Identifier: Apache-2.0
"""nova_core.ccboard.inventory | resolve tracked links and inspect physical vote sources without writes."""

import asyncio
import time
from dataclasses import dataclass, field

import discord

from nova_core import ccboard
from nova_core.ccboard.auditor import _LiveReaction, collect_live_reactions
from nova_core.ccboard.documents import BoardEntryDocument, ReactionDocument
from nova_core.ccboard.presentation import parse_jump_url
from nova_core.ccboard.sources import source_channels
from nova_core.ccboard.watcher import _get_entry_repo, _get_message_repo, _get_reaction_repo, board_header_target
from nova_core.client import intake
from nova_core.client.core import bot, config
from nova_core.client.messages import message_header
from nova_core.client.util import format_message_link
from nova_core.config import GuildCCBoard


_SCAN_SECONDS = 15
_SOURCE_SECONDS = 3


@dataclass
class Target:
    caller_id: int
    entry: BoardEntryDocument
    votes: dict[int, ReactionDocument]
    channels: dict[int, int | None]
    supplied: discord.Message
    original: discord.Message
    settings: GuildCCBoard
    new: bool = False


@dataclass
class Inventory:
    target: Target
    rows: dict[int, list[_LiveReaction]] = field(default_factory=dict)
    incomplete: set[int] = field(default_factory=set)
    missing: set[int] = field(default_factory=set)
    verified: set[int] = field(default_factory=set)

    @property
    def partial(self) -> bool:
        return bool(self.incomplete)


class SourceError(Exception):
    """the target is unavailable or changed while being inspected."""

    reason = 'unknown'

    def __init__(self, reason: str | None = None):
        self.reason = reason or type(self).reason
        super().__init__(self.reason)

    @property
    def feedback(self) -> str:
        return _FEEDBACK.get(self.reason, 'that message is unavailable for a board check')


_FEEDBACK = {
    'missing': "I couldn't find that message on Discord",
    'untracked': "I couldn't verify a tracked original for that message",
    'access': "I can't verify access to that message",
    'fetch': "I couldn't fetch that message from Discord",
    'intake': "that message doesn't meet this server's message intake rules",
    'snapshot': "I can't verify the stored message or its reply for board use",
    'copy': "I can't verify that board copy",
    'location': "the message location doesn't match the board records",
    'timeout': 'the board check timed out, try again',
    'orphan_votes': 'active votes already exist without a board entry',
    'private': 'the board requires a channel visible to everyone',
    'changed': 'the board records or settings changed during the check, try again',
    'ownership': 'multiple board entries claim the same message',
    'link': "I couldn't verify that message link for this server",
    'disabled': 'ccboard is disabled here',
    'excluded': 'that message is excluded from the board',
    'snapshot_missing': "I couldn't get a public copy of that message for the board",
    'author': "I couldn't verify the original author for that board entry",
}


class MissingSourceError(SourceError):
    """the message was confirmed missing."""

    reason = 'missing'


class UntrackedError(SourceError):
    """the original has no board entry."""

    reason = 'untracked'


def visible(caller: discord.Member, channel_id: int) -> bool:
    channel = bot.get_channel(channel_id)
    if not intake.allows_channel(caller.guild.id, channel):
        return False
    permissions = channel.permissions_for(caller)
    if isinstance(channel, discord.Thread) and channel.is_private() and not permissions.manage_threads and not any(member.id == caller.id for member in channel.members):
        return False
    return permissions.view_channel and permissions.read_message_history


async def _read(caller: discord.Member, channel_id: int, message_id: int) -> discord.Message:
    if not visible(caller, channel_id):
        raise SourceError('access')
    try:
        message = await bot.get_channel(channel_id).fetch_message(message_id)
    except discord.NotFound as exc:
        if exc.code == 10008:
            raise MissingSourceError from exc
        raise SourceError('fetch') from exc
    except (discord.HTTPException, OSError) as exc:
        raise SourceError('fetch') from exc
    if message.id != message_id or message.channel.id != channel_id or not intake.allows_message(caller.guild.id, message):
        raise SourceError('intake')
    return message


def _header(message: discord.Message) -> tuple[int, int] | None:
    return board_header_target(message_header(message), message.guild.id, message.author.id, bot.user.id if bot.user else None)


async def _snapshot(guild_id: int, original_id: int) -> tuple[BoardEntryDocument, dict[int, ReactionDocument]]:
    entry = await _get_entry_repo().get(original_id)
    if entry is None:
        raise UntrackedError
    if not intake.allows_entry(guild_id, entry) or entry.snapshot.message_id != original_id or (entry.snapshot.author.bot and entry.snapshot.refs.starboard_post):
        raise SourceError('snapshot')
    votes = await _get_reaction_repo().list_for_message(original_id, include_removed=True)
    return entry, {vote.user_id: vote for vote in votes if vote.guild_id == guild_id}


async def _locations(entry: BoardEntryDocument, votes: dict[int, ReactionDocument], settings: GuildCCBoard, supplied: discord.Message) -> dict[int, int | None]:
    channels = source_channels(entry, settings.channel_id, votes.values())
    if supplied.id not in channels:
        raise SourceError('copy')
    for display in set(entry.display_message_ids):
        if channels[display] is not None:
            continue
        evidence = {row.source_channel_id for row in votes.values() if row.source_message_id == display and row.source_channel_id > 0}
        evidence.update(loc.channel_id for loc in entry.display_locations if loc.message_id == display)
        if evidence:
            continue
        if display == supplied.id:
            channels[display] = supplied.channel.id
        else:
            saved = await _get_message_repo().get(display)
            if saved and saved.guild_id == entry.guild_id and saved.message_id == display:
                channels[display] = saved.channel_id
    if channels[supplied.id] != supplied.channel.id or channels[entry.message_id] != entry.channel_id:
        raise SourceError('location')
    return channels


async def validate_target(target: Target, caller: discord.Member) -> None:
    try:
        async with asyncio.timeout(5):
            await _check_snapshot(target, caller)
    except TimeoutError as exc:
        raise SourceError('timeout') from exc


async def _check_snapshot(target: Target, caller: discord.Member) -> None:
    entry = target.entry
    async with ccboard.get_lock(entry.message_id):
        await validate_locked(target, caller)


async def validate_locked(target: Target, caller: discord.Member) -> None:
    """recheck ownership and voter state with the original's lock already held."""
    entry = target.entry
    if target.new:
        if await _get_entry_repo().get(entry.message_id):
            raise SourceError('changed')
        # purge keeps removed rows. only live stored votes conflict with discovery.
        if await _get_reaction_repo().list_for_message(entry.message_id, include_removed=False):
            raise SourceError('orphan_votes')
        if not intake.allows_entry(caller.guild.id, entry):
            raise SourceError('snapshot')
    elif await _snapshot(caller.guild.id, entry.message_id) != (entry, target.votes):
        raise SourceError('changed')
    if await _get_entry_repo().conflicting_sources(entry.message_id, list(target.channels)):
        raise SourceError('ownership')
    if config.guild(caller.guild.id).ccboard != target.settings:
        raise SourceError('changed')
    for message in (target.original, target.supplied):
        if not visible(caller, message.channel.id) or not intake.allows_message(caller.guild.id, message):
            raise SourceError('access')


async def resolve_target(caller: discord.Member, link: str, *, recover: bool = False) -> Target:
    try:
        async with asyncio.timeout(10):
            return await _resolve(caller, link, recover=recover)
    except TimeoutError as exc:
        raise SourceError('timeout') from exc


async def _resolve(caller: discord.Member, link: str, *, recover: bool = False) -> Target:
    """verify a tracked target without enumerating reactions or creating an entry."""
    clean = link.strip().partition('?')[0]
    parsed = parse_jump_url(clean)
    guild_id = caller.guild.id
    if not parsed or format_message_link(*parsed) != clean or parsed[0] != guild_id or not intake.enabled(guild_id) or not bot.user:
        raise SourceError('link')
    settings = config.guild(guild_id).ccboard.model_copy(deep=True)
    if not settings.enabled:
        raise SourceError('disabled')
    supplied = await _read(caller, parsed[1], parsed[2])
    channel_id, original_id = _header(supplied) or (parsed[1], parsed[2])
    if settings.is_excluded(original_id):
        raise SourceError('excluded')
    new = False
    try:
        entry, votes = await _snapshot(guild_id, original_id)
    except UntrackedError:
        if not recover or supplied.id != original_id or supplied.author.id == bot.user.id or _header(supplied):
            raise
        from nova_core.ccboard.watcher import prepare_entry

        if not intake.public_source(guild_id, channel_id):
            raise SourceError('private') from None
        candidate = await prepare_entry(original_id, channel_id, guild_id, settings, int(time.time()))
        if candidate is None:
            raise SourceError('snapshot_missing') from None
        entry, votes, new = candidate, {}, True
        entry.is_dirty = False
    if entry.message_id != original_id or entry.channel_id != channel_id or original_id in [entry.starboard_message_id, *entry.display_message_ids]:
        raise SourceError('location')
    original = supplied if supplied.id == original_id else await _read(caller, channel_id, original_id)
    if _header(original) or original.author.id != entry.author_id or original.author.id == bot.user.id:
        raise SourceError('author')
    channels = await _locations(entry, votes, settings, supplied)
    target = Target(caller.id, entry, votes, channels, supplied, original, settings, new)
    await validate_target(target, caller)
    return target


async def _collect(result: Inventory, caller: discord.Member, source: int, channel: int) -> None:
    target = result.target
    entry = target.entry
    # link verification can predate the vote snapshot, so read current reactions again
    message = await _read(caller, channel, source)
    if source == entry.message_id and (message.author.id != entry.author_id or _header(message)):
        raise SourceError('author')
    if source != entry.message_id and _header(message) != (entry.channel_id, entry.message_id):
        return
    result.verified.add(source)
    rows, partial = await collect_live_reactions(message, configured_emojis=set(target.settings.emojis))
    result.rows[source] = rows
    if not partial:
        result.incomplete.discard(source)


async def _scan(result: Inventory, caller: discord.Member) -> None:
    for source, channel in result.target.channels.items():
        if channel is None:
            continue
        try:
            async with asyncio.timeout(_SOURCE_SECONDS):
                await _collect(result, caller, source, channel)
        except MissingSourceError:
            result.missing.add(source)
        except (TimeoutError, SourceError):
            continue


async def inspect_sources(target: Target, caller: discord.Member) -> Inventory:
    """bound the entire scan and each individual read without holding the watcher lock."""
    result = Inventory(target, incomplete=set(target.channels))
    if target.entry.guild_id != caller.guild.id or target.caller_id != caller.id:
        raise SourceError('access')
    await validate_target(target, caller)
    try:
        async with asyncio.timeout(_SCAN_SECONDS):
            await _scan(result, caller)
    except TimeoutError:
        pass
    await validate_target(target, caller)
    for source in list(result.verified):
        channel = target.channels[source]
        if channel is None or not visible(caller, channel):
            result.verified.discard(source)
            result.rows.pop(source, None)
            result.incomplete.add(source)
    return result


async def verified_board_link(caller: discord.Member, link: str) -> str | None:
    """recover a readable permalink when the original cannot be inspected."""
    parsed = parse_jump_url(link.strip())
    guild_id = caller.guild.id
    if not parsed or parsed[0] != guild_id or not visible(caller, parsed[1]):
        return None
    entries = _get_entry_repo()
    entry = await entries.get(parsed[2]) or await entries.get_by_starboard_message(parsed[2]) or await entries.get_by_display_message(parsed[2])
    if not entry or not entry.starboard_message_id or not intake.allows_entry(guild_id, entry) or not visible(caller, entry.channel_id):
        return None
    cfg = config.guild(guild_id).ccboard
    if not cfg.enabled or cfg.is_excluded(entry.message_id):
        raise SourceError('excluded')
    if parsed[2] == entry.message_id:
        if entry.channel_id != parsed[1]:
            return None
    else:
        supplied = await _read(caller, parsed[1], parsed[2])
        if _header(supplied) != (entry.channel_id, entry.message_id):
            return None
    board = await _read(caller, cfg.channel_id, entry.starboard_message_id)
    if _header(board) != (entry.channel_id, entry.message_id) or await entries.conflicting_sources(entry.message_id, [parsed[2], entry.message_id, board.id]):
        return None
    return format_message_link(guild_id, cfg.channel_id, board.id)
