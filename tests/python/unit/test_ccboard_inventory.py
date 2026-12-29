# SPDX-License-Identifier: Apache-2.0
"""tests.unit.test_ccboard_inventory | bot visibility and source inspection boundaries."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from nova_core.ccboard import inventory


@pytest.mark.parametrize(('member', 'manage', 'history', 'visible'), [(True, False, True, True), (False, False, True, False), (False, True, True, True), (True, True, False, False)])
def test_private_thread_visibility(guild, monkeypatch, member, manage, history, visible):
    caller = MagicMock(id=123, guild=MagicMock(id=guild.id, unavailable=False))
    thread = MagicMock(spec=discord.Thread)
    thread.guild = caller.guild
    thread.id = 1
    thread.parent_id = thread.parent.id = 2
    thread.parent.guild = thread.guild
    thread.me = thread.guild.me if member else None
    thread.is_private.return_value = True
    thread.members = []
    thread.permissions_for.side_effect = lambda who: discord.Permissions(view_channel=who is thread.guild.me, read_message_history=history, manage_threads=manage)
    monkeypatch.setattr(inventory.bot, 'get_channel', lambda channel: thread)
    assert inventory.visible(caller, 1) is visible


async def test_rejects_invalid_link_before_read(monkeypatch):
    caller = MagicMock(guild=MagicMock(id=1))
    read = AsyncMock()
    monkeypatch.setattr(inventory, '_read', read)
    for link in ('invalid', 'https://discord.com/channels/1/2/3bad', 'https://discord.com/channels/4/2/3'):
        with pytest.raises(inventory.SourceError):
            await inventory.resolve_target(caller, link)
    read.assert_not_awaited()


async def test_read_uses_current_reactions_and_retains_partial_state(monkeypatch):
    original = MagicMock(id=1, reactions=[])
    entry = MagicMock(message_id=1, author_id=2)
    target = MagicMock(entry=entry, original=original, supplied=original, channels={1: 3})
    fresh = MagicMock(id=1, author=MagicMock(id=2))
    read = AsyncMock(return_value=fresh)
    collect = AsyncMock(return_value=([], True))
    monkeypatch.setattr(inventory, '_read', read)
    monkeypatch.setattr(inventory, '_header', lambda message: None)
    monkeypatch.setattr(inventory, 'collect_live_reactions', collect)
    result = inventory.Inventory(target, incomplete={1})
    await inventory._scan(result, MagicMock())
    assert collect.await_args.args[0] is fresh
    assert result.partial
    assert result.rows == {1: []}


async def test_cancelled_scan_propagates(monkeypatch):
    monkeypatch.setattr(inventory, '_collect', AsyncMock(side_effect=asyncio.CancelledError))
    with pytest.raises(asyncio.CancelledError):
        await inventory._scan(inventory.Inventory(MagicMock(channels={1: 3})), MagicMock())
