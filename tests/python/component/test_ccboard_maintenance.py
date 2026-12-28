# SPDX-License-Identifier: Apache-2.0
"""tests.component.test_ccboard_maintenance | linked edits, recovery and duplicate cleanup."""

import time

import pytest
import pytest_asyncio

from nova_core.ccboard.repositories import EntryRepository, ReactionRepository
from nova_core.config import GuildCCBoard
from nova_core.database.models import (
    MessageAuthor,
    MessageContent,
    MessageDocument,
    MessageRefs,
)
from nova_core.database.repositories import MessageRepository


pytestmark = pytest.mark.component

test_guild = 1234567890
sb_channel = 4000000010
msg_channel = 4000000011
author_a = 100000010
author_bot = 100000099
user_1 = 200000010
user_2 = 200000020
user_3 = 200000030
reply_target_user = 200000040

msg_id = 8881000001
msg_id_bot_reply = 8881000002
reply_target_msg_id = 8881000099
sb_post_id = 8882000001


def _now() -> int:
    return int(time.time())


async def _seed(repos, mid, post=sb_post_id, users=(user_1,), author=author_a):
    from nova_core.ccboard.documents import BoardEntryDocument, ReactionDocument

    votes = [u for u in users if u != author]
    entry = BoardEntryDocument(message_id=mid, guild_id=test_guild, channel_id=msg_channel, author_id=author, snapshot=_message(mid, author_id=author), starboard_message_id=post, net_points=len(votes), positive_points=len(votes))
    await repos['entry'].upsert(entry)
    for user in votes:
        await repos['reaction'].upsert_active(ReactionDocument(message_id=mid, guild_id=test_guild, author_id=author, user_id=user, emoji_str='⭐', point_value=1, reacted_at=_now(), source_channel_id=msg_channel, source_message_id=mid))


def _message(message_id: int, *, author_id: int = author_a, bot: bool = False, reply_to: int | None = None) -> MessageDocument:
    return MessageDocument(
        message_id=message_id,
        guild_id=test_guild,
        channel_id=msg_channel,
        author=MessageAuthor(id=author_id, name=f'user-{author_id}', bot=bot),
        content=MessageContent(text='hello world'),
        refs=MessageRefs(reply_to=reply_to),
        created_at=_now() - 3600,
    )


@pytest_asyncio.fixture
async def board_repos(component_db, make_guild, public_channels):
    """wire real repositories into module singletons and configure ccboard emoji weights"""
    msg_repo = MessageRepository(component_db)
    reaction_repo = ReactionRepository(component_db)
    entry_repo = EntryRepository(component_db)

    await msg_repo.init_indexes()
    await reaction_repo.init_indexes()
    await entry_repo.init_indexes()

    cfg = make_guild(guild_id=test_guild)
    cfg.ccboard = GuildCCBoard(
        enabled=True,
        channel_id=sb_channel,
        emojis={'⭐': 1, '💀': -1},
        super_bonus=2,
        threshold=2,
    )

    import nova_core.ccboard as _ccboard
    import nova_core.client.messages as _messages

    _messages._message_repo = msg_repo
    _ccboard._reaction_repo = reaction_repo
    _ccboard._entry_repo = entry_repo

    yield {'msg': msg_repo, 'reaction': reaction_repo, 'entry': entry_repo, 'cfg': cfg}

    _messages._message_repo = None
    _ccboard._reaction_repo = None
    _ccboard._entry_repo = None


@pytest.mark.parametrize('legacy_order', [False, True])
async def test_linked_only_resumes_without_publishing(board_repos, monkeypatch, legacy_order, public_channels):
    from unittest.mock import AsyncMock, MagicMock

    import discord

    from nova_core.ccboard import guards, maintenance, repositories

    cfg = board_repos['cfg']
    cfg.ccboard.enabled = False
    posts = [sb_post_id + 3, sb_post_id + 1, sb_post_id + 2, sb_post_id, None]
    for offset, post in enumerate(posts):
        await _seed(board_repos, msg_id + offset, post, (user_1, user_2) if offset else (user_1,))
    channel = public_channels(cfg.ccboard.channel_id)
    monkeypatch.setattr(maintenance.bot, 'get_channel', lambda cid: channel if cid == channel.id else public_channels(cid))
    response = MagicMock()
    edit = AsyncMock(side_effect=[None, TimeoutError, discord.NotFound(response, 'missing'), discord.Forbidden(response, 'forbidden')])
    channel.get_partial_message.return_value.edit = edit
    with monkeypatch.context() as initial_run:
        if legacy_order:
            initial_run.setattr(repositories, '_BOARD_ORDER', [('message_id', 1)])
        with pytest.raises(TimeoutError):
            await maintenance.start(test_guild, 'linked', resume=False, background=False)
    status = await maintenance.status(test_guild)
    assert (status['completed'], status['total']) == (1, 4)
    assert edit.await_args_list[0].kwargs['content'].startswith('**1 stars** | ')
    assert edit.await_args_list[0].kwargs['embeds']
    cfg.ccboard.display_names = {'123': 'Edited'}
    with pytest.raises(guards.MaintenanceBlockedError, match='source changed'):
        await maintenance.start(test_guild, 'linked', resume=True, background=False)
    cfg.ccboard.display_names = {}
    await board_repos['entry'].set_starboard_message(msg_id + 3, None)
    result = await maintenance.start(test_guild, 'linked', resume=True, background=False)
    assert result['stats'] == {'edited': 1, 'missing': 1, 'forbidden': 1, 'changed': 1, 'excluded': 0}
    assert result['completed'] == 4
    expected = [3, 1, 1, 2] if legacy_order else [3, 2, 2, 1]
    assert [call.args[0] for call in channel.get_partial_message.call_args_list] == [sb_post_id + offset for offset in expected]
    channel.send.assert_not_called()
    channel.get_partial_message.return_value.reply.assert_not_called()
    for offset, post in enumerate(posts):
        entry = await board_repos['entry'].get(msg_id + offset)
        assert not entry.is_dirty
        assert entry.starboard_message_id == (None if offset == 3 else post)


async def test_scheduler_and_checkpoint_ownership(board_repos):
    import asyncio

    from nova_core.ccboard import guards, maintenance
    from nova_core.tasks import scheduler

    cfg = board_repos['cfg']
    cfg.ccboard.enabled = False
    assert await maintenance.status(test_guild) == {'state': 'idle'}
    result = await maintenance.start(test_guild, 'linked', resume=False)
    assert result['state'] == 'running'
    with pytest.raises(guards.MaintenanceBlockedError, match='already running'):
        await maintenance.start(test_guild, 'linked', resume=False)
    await asyncio.gather(*scheduler._jobs)
    assert (await maintenance.status(test_guild))['state'] == 'complete'
    repo = maintenance._repo()
    assert not await repo.save(test_guild, {'state': 'interrupted'}, previous=None)
    assert not await repo.save(test_guild, {'state': 'interrupted'}, previous='stale')
    assert (await maintenance.status(test_guild))['state'] == 'complete'


async def test_linked_votes_survive_live_removal(board_repos):
    from nova_core.ccboard import watcher

    guild = board_repos['cfg']
    cfg = guild.ccboard
    cfg.account_links = {str(user_2): str(user_1), str(user_3): str(author_a)}
    cfg.emojis = {'⭐': 5, '💀': -2}
    cfg.threshold = 6
    cfg.super_bonus = 1
    await board_repos['msg'].upsert(_message(msg_id))
    await watcher.handle_reaction_add(test_guild, msg_channel, msg_id, user_1, '💀', False, False)
    await watcher.handle_reaction_add(test_guild, msg_channel, msg_id, user_2, '⭐', True, False)
    entries = board_repos['entry']
    reactions = board_repos['reaction']
    entry = await entries.get(msg_id)
    assert entry.net_points == entry.positive_points == 6
    assert {r.user_id for r in await reactions.list_for_message(msg_id)} == {user_1, user_2}
    assert await reactions.leaderboard_most_given(test_guild, cfg=cfg) == [{'_id': user_1, 'total_given': 1}]
    cfg.enabled = True
    await watcher.handle_reaction_remove(test_guild, msg_channel, msg_id, user_2, '⭐')
    entry = await entries.get(msg_id)
    assert (entry.net_points, entry.positive_points) == (-2, 0)
    await watcher.handle_reaction_add(test_guild, msg_channel, msg_id, user_2, '⭐', False, False)
    assert (await entries.get(msg_id)).net_points == 5
    await watcher.handle_reaction_remove(test_guild, msg_channel, msg_id, user_1, '💀')
    assert (await entries.get(msg_id)).net_points == 5


async def test_account_links_rescore_history_and_combine_before_ranking(board_repos):
    from nova_core.ccboard.manager import ManagerTask

    guild = board_repos['cfg']
    cfg = guild.ccboard
    for offset, author in enumerate((author_a, user_1, user_2)):
        mid = msg_id + offset
        await _seed(board_repos, mid, sb_post_id + offset if offset != 2 else None, (user_3, reply_target_user, author_a), author)
    entries = board_repos['entry']
    reactions = board_repos['reaction']
    manager = ManagerTask()
    cfg.enabled = True
    cfg.account_links = {str(user_1): str(author_a), str(reply_target_user): str(user_3)}
    await manager._refresh_links(test_guild, cfg)
    records = [await entries.get(msg_id + i) for i in range(3)]
    assert [entry.net_points for entry in records] == [1, 1, 2]
    assert [entry.is_dirty for entry in records] == [True, True, False]
    assert records[1].snapshot.author.id == user_1
    assert await entries.leaderboard_most_starred(test_guild, limit=1, cfg=cfg) == [{'_id': author_a, 'starred_messages': 2}]
    received = await entries.leaderboard_most_stars(test_guild, cfg=cfg)
    assert {row['_id']: row['total_stars'] for row in received} == {author_a: 2, user_2: 2}
    assert await reactions.leaderboard_most_given(test_guild, cfg=cfg) == [{'_id': user_3, 'total_given': 3}, {'_id': author_a, 'total_given': 1}]
    cfg.account_links = {}
    await ManagerTask()._refresh_links(test_guild, cfg)
    assert [(await entries.get(msg_id + i)).net_points for i in range(3)] == [2, 3, 3]


@pytest.mark.parametrize('dry_run', [True, False])
async def test_recovery_resumes_within_channel(board_repos, monkeypatch, dry_run):
    """use pycord history and a durable checkpoint with only Discord transport stubbed."""
    import asyncio
    from datetime import UTC, datetime, timedelta
    from unittest.mock import AsyncMock

    import discord

    from nova_core.ccboard import guards, maintenance
    from nova_core.tasks import scheduler

    cfg = board_repos['cfg']
    cfg.ccboard.account_links = {str(user_2): str(user_1)}
    assert not await board_repos['entry'].distinct_channel_ids(test_guild)
    first = discord.utils.time_snowflake(datetime.now(UTC) - timedelta(days=1))
    page = [{'id': str(first + i)} for i in reversed(range(100))]
    future = discord.utils.time_snowflake(datetime.now(UTC) + timedelta(days=1))
    last = [{'id': str(future)}, {'id': str(first + 100)}]
    await board_repos['msg'].upsert(_message(first + 100))

    channel = _recovery_channel(cfg, page, last)
    channel.guild.channels = [channel]
    channel.guild.active_threads = AsyncMock(return_value=[])
    monkeypatch.setattr(maintenance.bot, 'get_guild', lambda _: channel.guild)
    http = channel._state.http
    monkeypatch.setattr(maintenance.bot, 'get_channel', lambda _: channel)
    with pytest.raises(TimeoutError):
        await maintenance.start(test_guild, 'recover', resume=False, dry_run=dry_run, background=False)
    status = await maintenance.status(test_guild)
    assert status['state'] == 'interrupted'
    assert status['completed'] == 0
    assert status['stats']['messages'] == 100
    assert 'recovery' not in status
    with pytest.raises(guards.MaintenanceBlockedError, match='confirmation mode'):
        await maintenance.start(test_guild, 'recover', resume=True, dry_run=not dry_run)
    with pytest.raises(guards.MaintenanceBlockedError, match='partial work'):
        await maintenance.start(test_guild, 'linked', resume=False)
    progress = await maintenance.start(test_guild, 'recover', resume=True, dry_run=dry_run)
    assert progress['state'] == 'running'
    assert progress['dry_run'] is dry_run
    await asyncio.gather(*scheduler._jobs)
    status = await maintenance.status(test_guild)
    assert status['state'] == 'complete'
    assert status['completed'] == status['total'] == 1
    assert status['stats']['messages'] == 101
    assert status['stats']['untracked'] == status['stats']['scanned'] == 1
    assert status['stats']['would_create' if dry_run else 'created'] == 1
    assert [call.kwargs['after'] for call in http.logs_from.await_args_list[1:]] == [first + 99, first + 99]
    recovered = await board_repos['entry'].get(first + 100)
    if dry_run:
        assert recovered is None
    else:
        assert recovered.is_dirty
        assert recovered.net_points == recovered.positive_points == 2


async def test_duplicate_audit_preserves_entries_and_active_votes(board_repos):
    from nova_core.ccboard.auditor import duplicate_report

    await _seed(board_repos, msg_id)
    await _seed(board_repos, sb_post_id, sb_post_id + 1, (user_1, user_2))
    entries = board_repos['entry']
    votes = board_repos['reaction']
    before = await entries.all_for_guild(test_guild)
    active = await votes.guild_votes(test_guild)
    report = await duplicate_report(board_repos['cfg'], author_a)
    assert len(report['duplicates']) == 1
    assert report['duplicates'][0]['votes'] == {'additional': {str(user_2): 1}, 'overlap': 1, 'conflicts': {}, 'ignored': 0}
    assert await entries.all_for_guild(test_guild) == before
    assert await votes.guild_votes(test_guild) == active
    assert await entries.duplicate_audit_rows(test_guild + 1) == {}


async def test_clearing_copy_keeps_votes_from_original(board_repos):
    await _seed(board_repos, msg_id, users=(user_1, user_2))
    repo = board_repos['reaction']
    vote = await repo.get_active(msg_id, user_2)
    vote.source_message_id = sb_post_id
    await repo.upsert_active(vote)
    assert await repo.soft_delete_all_for_message(msg_id, source_message_id=sb_post_id, emoji_str='💀', now=_now()) == 0
    assert await repo.soft_delete_all_for_message(msg_id, source_message_id=sb_post_id, now=_now()) == 1
    assert await repo.get_active(msg_id, user_1) is not None
    assert await repo.soft_delete_all_for_message(msg_id, now=_now()) == 1


async def test_duplicate_removal_retains_original_votes_and_checkpoint(board_repos, monkeypatch):
    """use real repositories for removal, retaining the legitimate board link for future redirects."""
    from unittest.mock import MagicMock

    from nova_core.ccboard import auditor, duplicates, maintenance
    from nova_core.ccboard.documents import BoardEntryDocument
    from nova_core.ccboard.guards import MaintenanceBlockedError

    guild = board_repos['cfg']
    await _seed(board_repos, msg_id)
    entries = board_repos['entry']
    votes = board_repos['reaction']
    original = await entries.get(msg_id)
    nested = BoardEntryDocument(message_id=sb_post_id, channel_id=sb_channel, author_id=author_bot, guild_id=test_guild, snapshot=_message(sb_post_id, author_id=author_bot, bot=True))
    await entries.upsert(nested)
    assert not await entries.delete_duplicate(nested.model_copy(update={'starboard_message_id': 999}))
    vote = await votes.get_active(msg_id, user_1)
    await votes.upsert_active(vote.model_copy(update={'message_id': sb_post_id, 'author_id': author_bot}))
    guild.ccboard.enabled = False
    bot = MagicMock()
    bot.user.id = author_bot
    monkeypatch.setattr(duplicates, 'bot', bot)
    checkpoint = maintenance.Progress(operation='recover', state='interrupted', fingerprint='test', total=64, completed=25, stats={})
    await maintenance._save(test_guild, checkpoint)
    report = await auditor.duplicate_report(guild, author_bot)
    result = await duplicates.remove_duplicates(guild, report['revision'])
    assert result == {'unposted': 1, 'deleted': 0, 'missing': 0, 'skipped': []}
    bot.get_channel.assert_not_called()
    assert await entries.get_by_starboard_message(sb_post_id) == original
    assert await entries.get(sb_post_id) is None
    assert await votes.get_active(msg_id, user_1) == vote
    assert await votes.get_active(sb_post_id, user_1) is None
    assert (await votes.list_for_message(sb_post_id))[0].removed
    assert (await maintenance.status(test_guild)) == checkpoint.report()
    with pytest.raises(MaintenanceBlockedError, match='report changed'):
        await duplicates.remove_duplicates(guild, report['revision'])


def _recovery_channel(cfg, page, last):
    from unittest.mock import AsyncMock, MagicMock

    import discord

    class Channel(discord.TextChannel):
        def __init__(self):
            self.id = msg_channel
            self.guild = MagicMock(id=cfg.id, unavailable=False)
            self._state = MagicMock()

        def permissions_for(self, member):
            return discord.Permissions(view_channel=True, read_message_history=True)

        async def _get_channel(self):
            return self

    channel = Channel()
    http = channel._state.http
    http.logs_from = AsyncMock(side_effect=[page, TimeoutError, last])
    channel._state.create_message.side_effect = lambda channel, data: MagicMock(id=int(data['id']), guild=channel.guild, channel=channel, reference=None, snapshots=[], reactions=[MagicMock(emoji='⭐')] if data in last else [])
    reaction = MagicMock(emoji='⭐')
    reaction.count_details.burst = 0
    reaction.count_details.normal = 3
    reaction.users.return_value.__aiter__.return_value = [MagicMock(id=user, bot=False) for user in (user_1, user_2, user_3)]
    channel.fetch_message = AsyncMock(return_value=MagicMock(reactions=[reaction]))
    return channel
