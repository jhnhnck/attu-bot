# SPDX-License-Identifier: Apache-2.0
"""tests.unit.test_retention | retention opt-in, backfill windows and delivery safety."""

import time
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from fastapi import HTTPException
from freezegun import freeze_time

from attu_models.documents import MessageIntake
from nova_core.bridge import router
from nova_core.client import intake, retention
from nova_core.tasks import message_backfill
from nova_core.tasks.retention import RetentionTask


pytestmark = pytest.mark.unit


@freeze_time('2026-12-24 12:00:00')
async def test_bounds_and_no_replay(guild_pair, monkeypatch):
    primary, secondary = guild_pair
    assert not retention.active(secondary.id)
    primary.retention = secondary.retention = '30/90'
    secondary.intake = MessageIntake(enabled=True, excluded=[])
    assert not retention.active(primary.id)
    guild = MagicMock(id=secondary.id, unavailable=False)
    channel = MagicMock(spec=discord.TextChannel, guild=guild, id=333)
    channel.permissions_for.return_value = discord.Permissions.all()
    before = int(time.time()) - retention.HISTORY_SECONDS
    msg = MagicMock(guild=guild, channel=channel, reference=None, snapshots=[], created_at=datetime.fromtimestamp(before - 1, tz=UTC))
    assert not intake.allows_message(secondary.id, msg)

    async def history(**kwargs):
        yield msg

    channel.history.side_effect = history
    repo = AsyncMock()
    repo.get_latest_in_channel.return_value = None
    monkeypatch.setattr(message_backfill, '_get_repo', lambda: repo)
    await message_backfill.MessageBackfillTask()._backfill_channel(secondary.id, channel)
    assert channel.history.call_args.kwargs['after'].id == discord.utils.time_snowflake(datetime.fromtimestamp(before, tz=UTC)) - 1
    repo.upsert.assert_not_awaited()
    msg.created_at = datetime.fromtimestamp(before, tz=UTC)
    assert intake.allows_message(secondary.id, msg)


async def test_no_expiry_or_preview_for_primary(guild_pair, monkeypatch):
    monkeypatch.setattr(router.bot, '_bot_initialized', True)
    get_repo = MagicMock()
    monkeypatch.setattr(retention, 'repository', get_repo)
    await RetentionTask().run()
    with pytest.raises(HTTPException) as error:
        await router.ops_retention(router.RetentionRequest(guild_id='111'))
    assert error.value.status_code == 403
    get_repo.assert_not_called()


async def test_admin_purge_prevents_replay_and_rejects_foreign_entry(guild_pair, monkeypatch):
    from nova_core import ccboard

    _, guild = guild_pair
    guild.retention = '30/90'
    entry = MagicMock(guild_id=222, message_id=123, starboard_message_id=None)
    entries = AsyncMock()
    entries.get.return_value = entry
    repo = AsyncMock()
    monkeypatch.setattr(ccboard, '_entry_repo', entries)
    monkeypatch.setattr(ccboard, '_reaction_repo', AsyncMock())
    monkeypatch.setattr(retention, 'repository', lambda: repo)
    with pytest.raises(HTTPException):
        await router.ops_ccboard_purge(router.CcboardPurgeRequest(guild_id=111, message_id=123))
    repo.forget_source.assert_not_called()
    await router.ops_ccboard_purge(router.CcboardPurgeRequest(guild_id=222, message_id=123))
    repo.forget_source.assert_awaited_once_with(222, 123)


async def test_receipt_review_expires_and_requires_same_private_channel(guild_pair, monkeypatch):
    _, guild = guild_pair
    guild.channels.logs = 333
    channel = MagicMock(spec=discord.TextChannel, guild=MagicMock(id=guild.id))
    channel.permissions_for.return_value = discord.Permissions.none()
    monkeypatch.setattr(retention.bot, 'get_channel', lambda _: channel)
    monkeypatch.setattr(retention, '_reviews', {guild.id: (333, time.monotonic())})
    assert retention.reviewed(guild.id)
    channel.permissions_for.return_value.view_channel = True
    assert not retention.reviewed(guild.id)
    channel.permissions_for.return_value.view_channel = False
    guild.channels.logs = 444
    assert not retention.reviewed(guild.id)
    guild.channels.logs = 333
    retention._reviews[guild.id] = (333, time.monotonic() - 901)
    assert not retention.reviewed(guild.id)


async def test_retention_bridge_checks_scope_and_review(guild_pair, monkeypatch):
    _, guild = guild_pair
    monkeypatch.setattr(router.bot, '_bot_initialized', True)
    preview = AsyncMock(return_value={'guild_id': str(guild.id)})
    monkeypatch.setattr(retention, 'inventory', preview)
    assert await router.ops_retention(router.RetentionRequest(guild_id='222')) == {'guild_id': '222'}
    result = await router.ops_retention(router.RetentionRequest(guild_id='222', check_review=True))
    assert result == {'guild_id': '222', 'reviewed': False}
    preview.assert_awaited_once_with(222)


async def test_shared_locks_released_after_expiry():
    import asyncio

    from nova_core.ccboard import get_lock

    gate = get_lock(88888)
    async with gate:
        assert get_lock(88888) is gate
        assert get_lock(88888).locked()
    assert not gate.locked()
    assert isinstance(gate, asyncio.Lock)
