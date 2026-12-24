# SPDX-License-Identifier: Apache-2.0
"""tests.python.unit.test_bridge_channels | channel lookup with unsupported discord channel types."""

from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from nova_core.bridge import discord_integration as integration


@pytest.fixture
def channel_bot(monkeypatch):
    """only mock the network. pycord parses the same channels for REST and the gateway."""
    state = MagicMock()
    channels = [{'type': 20, 'id': '42'}, {'type': 0, 'id': '43', 'name': 'general', 'position': 1}]
    state.http.get_all_guild_channels = AsyncMock(return_value=channels)
    state.http.get_active_threads = AsyncMock(return_value={'threads': [], 'members': []})
    bot = MagicMock()
    bot.fetch_guild = AsyncMock(return_value=discord.Guild(data={'id': '11'}, state=state))
    bot.get_guild.return_value = discord.Guild(data={'id': '11', 'channels': channels}, state=state)
    monkeypatch.setattr(integration, 'bot', bot)
    monkeypatch.setattr(integration, '_cache', integration.DiscordCache())
    return bot


async def test_unsupported_type_keeps_known_channels_and_fetches_threads(channel_bot):
    result = await integration.get_guild_channels(11)
    assert result == [{'id': '43', 'name': 'general', 'type': 'text', 'position': 1, 'is_thread': False, 'category_id': None}]
    channel_bot.get_guild.assert_called_once_with(11)
    channel_bot.fetch_guild.return_value._state.http.get_active_threads.assert_awaited_once_with(11)


async def test_unsupported_type_without_gateway_cache_fails_cleanly(channel_bot):
    channel_bot.get_guild.return_value = None
    assert await integration.get_guild_channels(11) is None
    assert integration._cache.get('channels:11') is None


async def test_channel_network_error_does_not_use_stale_cache(channel_bot):
    channel_bot.fetch_guild.return_value._state.http.get_all_guild_channels.side_effect = TimeoutError()
    assert await integration.get_guild_channels(11) is None
    channel_bot.get_guild.assert_not_called()


async def test_supported_channels_use_fresh_response(channel_bot):
    state = channel_bot.fetch_guild.return_value._state
    state.http.get_all_guild_channels.return_value = [{'type': 0, 'id': '44', 'name': 'new', 'position': 0}]
    channels = await integration.get_guild_channels(11)
    assert [channel['id'] for channel in channels] == ['44']
    channel_bot.get_guild.assert_not_called()


async def test_unavailable_gateway_guild_does_not_supply_channels(channel_bot):
    channel_bot.get_guild.return_value.unavailable = True
    assert await integration.get_guild_channels(11) is None
    assert integration._cache.get('channels:11') is None
