# SPDX-License-Identifier: Apache-2.0
"""tests.component.test_retention | partitioned expiry and board source protection in MongoDB."""

import time
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from freezegun import freeze_time

from nova_core.client import retention
from nova_core.database.retention import RetentionRepository
from nova_core.tasks.retention import RetentionTask


pytestmark = pytest.mark.component


@pytest.fixture
def policy(component_db, guild_pair, monkeypatch):
    primary, secondary = guild_pair
    primary.retention = secondary.retention = '30/90'
    secondary.channels.logs = 333
    repo = RetentionRepository(component_db)
    monkeypatch.setattr(retention, 'repository', lambda: repo)
    monkeypatch.setattr(retention, '_reviews', {})
    return repo


@freeze_time('2026-12-24 12:00:00', real_asyncio=True)
async def test_history_inventory_replay_and_isolation(policy, guild_pair):
    repo = policy
    before = int(time.time()) - retention.HISTORY_SECONDS
    for gid in (111, 222):
        for mid in range(1, 7):
            await repo.messages.insert_one({'guild_id': gid, 'message_id': mid, 'created_at': before if mid == 2 else before - 1, 'edited_at': before + 100, 'deleted': mid == 4})
        for mid in (3, 4, 5):
            await repo.entries.insert_one({'guild_id': gid, 'message_id': mid, 'snapshot': {'created_at': before - 1}, 'starboard_message_id': None if mid == 5 else 44})
            await repo.votes.insert_one({'guild_id': gid, 'message_id': mid})
    report = await retention.inventory(222)
    assert report['messages_due'] == 4
    assert report['featured_kept'] == 1
    assert report['unposted_due'] == 1
    assert await repo.messages.count_documents({}) == 12
    await RetentionTask().run()
    await RetentionTask().run()
    assert await repo.messages.count_documents({'guild_id': 111}) == 6
    assert await repo.entries.count_documents({'guild_id': 111}) == 3
    assert {row['message_id'] async for row in repo.messages.find({'guild_id': 222})} == {2, 3}
    assert {row['message_id'] async for row in repo.votes.find({'guild_id': 222})} == {3}
    assert await retention.allow_snapshot(222, 3, before - 1)
    assert not await retention.allow_snapshot(222, 5, before - 1)
    assert not await retention.allow_snapshot(222, 4, before + 1)
    await retention.original_deleted(222, [3])
    assert not await retention.allow_snapshot(222, 3, before + 1)
    await RetentionTask().run()
    assert await repo.messages.count_documents({'guild_id': 222}) == 1
    assert await repo.entries.count_documents({'guild_id': 222}) == 0
    assert not await repo.blocked(111, 3)


@freeze_time('2026-12-24 12:00:00', real_asyncio=True)
async def test_only_proven_moderation_deliveries_expire(policy, monkeypatch):
    repo = policy
    channel = MagicMock(spec=discord.TextChannel, id=333, guild=MagicMock(id=222))
    channel.permissions_for.return_value = discord.Permissions.none()
    bot = MagicMock(user=MagicMock(id=999))
    bot.get_channel.return_value = channel
    monkeypatch.setattr(retention, 'bot', bot)
    before = int(time.time()) - retention.LOG_SECONDS
    messages = {}
    for mid in range(1, 10):
        created = before if mid == 2 else before - 1
        message = MagicMock(id=mid, channel=channel, guild=channel.guild, author=bot.user, webhook_id=None, created_at=datetime.fromtimestamp(created, tz=UTC), delete=AsyncMock())
        messages[mid] = message
        if mid != 3:
            await retention.record_log(222, message)
    messages[4].author = MagicMock(id=55, bot=False)
    messages[5].author = MagicMock(id=66, bot=True)
    messages[6].webhook_id = 7
    messages[7].channel = MagicMock(id=456)
    messages[8].guild = MagicMock(id=111)
    messages[9].created_at = datetime.fromtimestamp(before, tz=UTC)
    await repo.record_log(111, 333, 10, 999, before - 1)
    await repo.record_log(222, 444, 11, 999, before - 1)
    channel.fetch_message = AsyncMock(side_effect=messages.__getitem__)
    assert not retention.reviewed(222)
    report = await retention.inventory(222)
    assert report['log_receipts_due'] == 7
    assert retention.reviewed(222)
    channel.fetch_message.assert_not_called()
    await RetentionTask().run()
    messages[1].delete.assert_awaited_once()
    for mid in range(2, 10):
        messages[mid].delete.assert_not_called()
    assert await repo.logs.count_documents({}) == 9
    assert await repo.logs.find_one({'message_id': 1}) is None
