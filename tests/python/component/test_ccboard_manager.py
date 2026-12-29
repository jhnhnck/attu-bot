# SPDX-License-Identifier: Apache-2.0
"""tests.python.component.test_ccboard_manager | settled-entry pickup query."""

import time
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

from attu_models import MessageAuthor, MessageContent, MessageDocument, MessageRefs
from nova_core.ccboard import manager
from nova_core.ccboard.documents import BoardEntryDocument
from nova_core.ccboard.repositories import EntryRepository


pytestmark = pytest.mark.component

test_guild = 1234567890
other_guild = 9999999999
channel_id = 5555555555
author_id = 100000010


def _now() -> int:
    return int(time.time())


def _snapshot(message_id: int) -> MessageDocument:
    return MessageDocument(
        message_id=message_id,
        guild_id=test_guild,
        channel_id=channel_id,
        author=MessageAuthor(id=author_id, name=f'user-{author_id}', bot=False),
        content=MessageContent(text='hello'),
        refs=MessageRefs(),
        created_at=_now() - 3600,
    )


def _entry(
    message_id: int,
    *,
    guild: int = test_guild,
    is_dirty: bool = True,
    last_reaction_at: int = 0,
) -> BoardEntryDocument:
    return BoardEntryDocument(
        message_id=message_id,
        channel_id=channel_id,
        guild_id=guild,
        author_id=author_id,
        net_points=2,
        positive_points=2,
        last_reaction_at=last_reaction_at,
        is_dirty=is_dirty,
        snapshot=_snapshot(message_id),
    )


@pytest_asyncio.fixture
async def entry_repo(component_db):
    repo = EntryRepository(component_db)
    await repo.init_indexes()
    return repo


class TestFindSettled:
    async def test_returns_only_dirty_settled_entries(self, entry_repo):
        """only entries where is_dirty=True and last_reaction_at <= now-debounce are returned"""
        now = _now()
        await entry_repo.upsert(_entry(1001, is_dirty=True, last_reaction_at=now - 120))
        await entry_repo.upsert(_entry(1002, is_dirty=True, last_reaction_at=now - 30))
        await entry_repo.upsert(_entry(1003, is_dirty=False, last_reaction_at=now - 120))
        await entry_repo.upsert(_entry(1004, guild=other_guild, is_dirty=True, last_reaction_at=now - 120))

        results = await entry_repo.find_settled(test_guild, now=now, debounce_seconds=60, limit=50)
        message_ids = {e.message_id for e in results}
        assert message_ids == {1001}

    async def test_respects_limit(self, entry_repo):
        """find_settled honors the limit parameter"""
        now = _now()
        for mid in range(2010, 2000, -1):
            await entry_repo.upsert(_entry(mid, is_dirty=True, last_reaction_at=now - 120))

        results = await entry_repo.find_settled(test_guild, now=now, debounce_seconds=60, limit=3)
        assert [entry.message_id for entry in results] == [2001, 2002, 2003]

    async def test_regen_orders_by_board_post_before_limiting_batch(self, entry_repo):
        for original, post in [(1001, 2002), (1002, 2003), (1003, 2001), (1004, None), (1000, None)]:
            entry = _entry(original, is_dirty=False)
            entry.starboard_message_id = post
            await entry_repo.upsert(entry)
        await entry_repo.mark_all_dirty(test_guild)
        batch = await entry_repo.find_settled(test_guild, now=_now(), limit=2)
        assert [entry.message_id for entry in batch] == [1002, 1001]
        for entry in batch:
            await entry_repo.mark_synced(entry.message_id, now=_now())
        remaining = await entry_repo.find_settled(test_guild, now=_now())
        assert [entry.message_id for entry in remaining] == [1003, 1000, 1004]
        assert await entry_repo.linked_posts(test_guild) == [(1002, 2003), (1001, 2002), (1003, 2001)]

    async def test_visibility_skips_leave_room_for_new_posts(self, entry_repo, guild, public_channels, monkeypatch):
        """exercise the real queue and intake checks, replacing only Discord delivery."""
        guild.ccboard.enabled = True
        monkeypatch.setattr(manager, '_get_entry_repo', lambda: entry_repo)
        task = manager.ManagerTask()
        task._applied_links[test_guild] = guild.ccboard.account_links.copy()
        sync = AsyncMock(return_value=None)
        monkeypatch.setattr(task, '_sync_post', sync)
        for mid in range(1, 51):
            blocked = _entry(mid)
            blocked.starboard_message_id = 1000 + mid
            blocked.channel_id = blocked.snapshot.channel_id = guild.channels.logs
            await entry_repo.upsert(blocked)
        for mid in (53, 52, 51):
            candidate = _entry(mid)
            candidate.snapshot.public = False
            candidate.positive_points = candidate.net_points = 12
            await entry_repo.upsert(candidate)

        await task.run()
        assert [call.args[0].message_id for call in sync.await_args_list] == [51, 52, 53]
        pending = await entry_repo.find_settled(test_guild, now=_now())
        assert [entry.message_id for entry in pending] == list(range(50, 0, -1))
        blocked.channel_id = blocked.snapshot.channel_id = candidate.channel_id
        await entry_repo.upsert(blocked)
        await task.run()
        assert sync.await_count == 4
        assert sync.await_args.args[0].message_id == 50

    async def test_empty_when_nothing_dirty(self, entry_repo):
        """no dirty entries -> empty list"""
        now = _now()
        await entry_repo.upsert(_entry(3001, is_dirty=False, last_reaction_at=now - 120))

        results = await entry_repo.find_settled(test_guild, now=now, debounce_seconds=60, limit=50)
        assert results == []


async def test_independent_queue_limits_and_backlog(entry_repo, guild, public_channels, monkeypatch):
    """use real selection and scoring with small batches and a stub for Discord writes."""
    from freezegun import freeze_time

    with freeze_time('2026-12-25 12:00:00'):
        guild.ccboard.enabled = True
        guild.ccboard.threshold = 6
        guild.ccboard.negative_threshold = -6
        monkeypatch.setattr(manager, '_get_entry_repo', lambda: entry_repo)
        monkeypatch.setattr(manager, '_BATCH_LIMIT', 2)
        task = manager.ManagerTask()
        task._applied_links[test_guild] = guild.ccboard.account_links.copy()
        sync = AsyncMock(return_value=None)
        monkeypatch.setattr(task, '_sync_post', sync)
        for mid in range(12, 0, -1):
            row = _entry(mid)
            if mid >= 9:
                row.starboard_message_id = 2000 - mid
            if mid in (8, 12):
                row.channel_id = row.snapshot.channel_id = guild.channels.logs
            if mid == 7:
                row.last_reaction_at = _now() - 59
            if mid in (4, 6):
                row.positive_points = row.net_points = 12
            if mid == 5:
                row.net_points = -4
                row.last_reaction_at = _now() - 60
            await entry_repo.upsert(row)
        await entry_repo.upsert(_entry(13, is_dirty=False))
        await entry_repo.upsert(_entry(14, guild=other_guild))
        report = await manager.backlog(test_guild)
        assert report == {
            'enabled': True,
            'intake': True,
            'total': 13,
            'dirty': 12,
            'waiting': 1,
            'settled': 11,
            'edits': 4,
            'unposted': 7,
            'blocked_edits': 1,
            'blocked_unposted': 1,
            'qualifying': 3,
            'below_threshold': 3,
        }
        await task.run()
        assert [call.args[0].message_id for call in sync.await_args_list] == [4, 5, 9, 10]
        assert (await manager.backlog(test_guild))['dirty'] == 8
        sync.reset_mock()
        await task.run()
        assert [call.args[0].message_id for call in sync.await_args_list] == [6, 1, 11]
