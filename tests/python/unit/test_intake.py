# SPDX-License-Identifier: Apache-2.0
"""tests.unit.test_intake | guild boundaries across live, historical and queued messages."""

from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from fastapi import HTTPException
from freezegun import freeze_time

from attu_models.documents import MessageIntake
from nova_core.bridge.router import ops_inspect_message
from nova_core.ccboard import watcher
from nova_core.ccboard.manager import ManagerTask
from nova_core.client import events, intake, messages
from nova_core.client.calendar import get_year_status
from nova_core.client.core import config
from nova_core.tasks import message_backfill, nova_year


pytestmark = pytest.mark.unit


def source(channel):
    return MagicMock(id=888, channel=channel, guild=channel.guild, content='excluded-canary', reference=None, snapshots=[], attachments=[AsyncMock()], reactions=[])


@freeze_time('2024-01-02 12:00:00')
def test_secondary_requires_explicit_opt_in_and_uses_own_epoch(make_guild, public_channels):
    primary = make_guild()
    other = make_guild(guild_id=222, year=2024)
    config.guild_entries[-1].role = 'secondary'
    channel = public_channels(333)
    assert intake.allows_channel(primary.id, channel)
    assert not intake.enabled(other.id)
    assert not intake.enabled(999)
    other.intake = MessageIntake(enabled=True, excluded=[])
    assert intake.enabled(other.id)
    assert not intake.allows_channel(other.id, channel)
    assert get_year_status(primary.id)[1] == 1
    assert get_year_status(other.id)[1] == 2024
    primary.intake = MessageIntake(enabled=False, excluded=[])
    assert not intake.allows_channel(primary.id, channel)
    assert intake.enabled(other.id)


@pytest.mark.parametrize('thread', [False, True])
async def test_excluded_source_never_reaches_history_attachments_inspection_or_logs(guild, public_channels, monkeypatch, thread):
    guild.intake = MessageIntake(enabled=True, excluded=['333'])
    parent = public_channels(333)
    channel = parent
    if thread:
        channel = MagicMock(spec=discord.Thread, id=334, guild=parent.guild, parent=parent, parent_id=333)
    monkeypatch.setattr(intake.bot, 'get_channel', lambda _: channel)
    msg = source(channel)
    repo = AsyncMock()
    monkeypatch.setattr(messages, '_get_repo', lambda: repo)
    monkeypatch.setattr(message_backfill, '_get_repo', lambda: repo)
    build = AsyncMock()
    monkeypatch.setattr(messages, 'build_message_doc', build)
    monkeypatch.setattr(message_backfill, 'build_message_doc', build)
    await events.on_message(msg)
    await messages.store_message(msg)
    task = message_backfill.MessageBackfillTask()
    assert not await task._backfill_channel(guild.id, channel)
    assert not await task._reconcile_recent_channel(guild.id, channel)
    assert not await task._reconcile_message(guild.id, msg)
    with pytest.raises(HTTPException) as denied:
        await ops_inspect_message(guild.id, channel.id, msg.id)
    assert denied.value.status_code == 403
    assert await watcher._fetch_message_from_discord(msg.id, channel.id, guild.id) is None
    payload = MagicMock(guild_id=guild.id, channel_id=channel.id, message_id=msg.id, cached_messages=[msg])
    for callback, name in [(events.on_raw_message_edit, 'log_edit'), (events.on_raw_message_delete, 'log_delete'), (events.on_raw_bulk_message_delete, 'log_bulk_delete')]:
        log = AsyncMock()
        monkeypatch.setattr(messages, name, log)
        await callback(payload)
        log.assert_not_awaited()
    build.assert_not_awaited()
    channel.history.assert_not_called()
    channel.fetch_message.assert_not_called()
    msg.attachments[0].read.assert_not_called()
    assert not repo.mock_calls


async def test_reload_during_backfill_and_blocked_reference(guild, public_channels, monkeypatch):
    msg = source(public_channels(444))
    msg.reference = discord.MessageReference(message_id=777, guild_id=guild.id, channel_id=333)
    guild.intake = MessageIntake(enabled=True, excluded=['333'])
    assert not intake.allows_message(guild.id, msg)
    msg.reference = None
    assert intake.allows_message(guild.id, msg)
    repo = AsyncMock()
    monkeypatch.setattr(message_backfill, '_get_repo', lambda: repo)

    async def reload_before_write(message):
        guild.intake = MessageIntake(enabled=False, excluded=[])
        return MagicMock()

    monkeypatch.setattr(message_backfill, 'build_message_doc', reload_before_write)
    assert not await message_backfill.MessageBackfillTask()._reconcile_message(guild.id, msg)
    repo.upsert.assert_not_called()


async def test_cached_reply_and_queued_post_rechecked(guild, public_channels, monkeypatch):
    from nova_core.ccboard import manager

    guild.ccboard.enabled = True
    guild.intake = MessageIntake(enabled=True, excluded=['333'])
    snapshot = MagicMock(guild_id=guild.id, channel_id=444, public=False)
    snapshot.content.forwarded = False
    snapshot.refs.reply_to = 777
    reply = MagicMock(guild_id=guild.id, channel_id=333, public=False)
    reply.content.forwarded = False
    repo = AsyncMock()
    repo.get.return_value = reply
    monkeypatch.setattr(watcher, '_get_message_repo', lambda: repo)
    assert await watcher._resolve_reply_snapshot(snapshot, guild.id) is None
    entry = MagicMock(guild_id=guild.id, channel_id=444, message_id=888, snapshot=snapshot, reply_snapshot=reply)
    entry.is_dirty = True
    entry.last_reaction_at = 0
    entry.starboard_message_id = None
    repo.get.return_value = entry
    repo.find_settled.side_effect = [[entry], [], [entry], []]
    monkeypatch.setattr(manager, '_get_entry_repo', lambda: repo)
    task = ManagerTask()
    task._refresh_links = AsyncMock()
    task._sync_post = AsyncMock()
    await task.run()
    # the mock bypasses query filtering, so this also exercises the in-lock recheck
    eligible = repo.find_settled.await_args.kwargs['eligible']
    assert not eligible(entry)
    task._sync_post.assert_not_awaited()
    repo.mark_synced.assert_not_awaited()
    guild.intake = MessageIntake(enabled=True, excluded=[])
    assert eligible(entry)
    await task.run()
    task._sync_post.assert_awaited_once()


async def test_no_year_links_skips_lookup(guild, monkeypatch):
    lookup = AsyncMock()
    monkeypatch.setattr(nova_year.Year, 'all_for_guild', lookup)
    await nova_year.job_construct_year_links(guild.id)
    lookup.assert_not_awaited()


def test_log_channel_is_never_a_public_board_source(guild, public_channels):
    guild.channels.logs = 333
    guild.ccboard.enabled = True
    assert intake.public_source(guild.id, 444)
    assert not intake.public_source(guild.id, 333)
    assert not intake.allows_snapshot(guild.id, MagicMock(guild_id=guild.id, channel_id=333, public=True))
