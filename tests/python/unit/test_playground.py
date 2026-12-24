# SPDX-License-Identifier: Apache-2.0
"""tests.unit.test_playground | community profiles, board scoring and game isolation."""

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from nova_core.bridge import router
from nova_core.ccboard.builder import build_content
from nova_core.client.core import config
from nova_core.client.personality import render
from nova_core.config import BotConfig, GuildCCBoard
from nova_core.eggs import hatching
from nova_core.starboard import _starboard_enabled


pytestmark = pytest.mark.unit


def test_community_profiles(guild_pair, monkeypatch):
    primary, second = guild_pair
    second.profile = 'playground'
    monkeypatch.setattr(config, 'bot', BotConfig(name='Nova', welcome_message='hi {mention}'))
    assert render(primary.id, 'welcome', user='Pat') == 'hi Pat'
    assert render(primary.id, 'streak3', user='Pat') == '**Pat sweaps!**'
    assert render(primary.id, 'new_year', role='all', year='91') == 'all 91 PC. (weap)'
    assert render(second.id, 'welcome', user='Pat') == 'Welcome to the Playground! Pat!'
    assert render(second.id, 'new_year', role='all', year='2027') == 'all The year is now 2027 AD :fireworks:'
    second.messages = {'streak3': 'well done {user}'}
    assert render(second.id, 'streak3', user='Pat') == 'well done Pat'
    second.messages = {}
    assert render(second.id, 'streak3', user='Pat') == 'Pat is on a streak!'


async def test_no_secondary_game_even_with_stale_settings(guild_pair):
    primary, second = guild_pair
    assert config.eggs_enabled(primary.id)
    second.eggs = True
    second.starboard.enabled = True
    assert not _starboard_enabled(second.id)
    assert await hatching.collect_egg(second.id, 42, 'Pat') == ('disabled', None)
    assert await hatching.hatch_egg(second.id, 42) == ('disabled', None)
    assert await hatching.get_or_create_user_thread(second.id, 42, 'Pat') is None
    with pytest.raises(ValueError, match='disabled'):
        await hatching.transfer_egg(second.id, 'egg', 42, 43, 'Pat')


def test_playground_votes(guild_pair):
    _, second = guild_pair
    path = Path(__file__).parents[2] / 'fixtures/playground-ccboard.json'
    board = GuildCCBoard.model_validate_json(path.read_bytes())
    second.ccboard = board
    board.enabled = True
    assert not config.eggs_enabled(second.id)
    assert list(board.emojis.values()) == [5, 5, 4, 3, 2, 1, 1]
    for emoji, weight in board.emojis.items():
        for burst in (False, True):
            points = board.reaction_points(emoji, is_super=burst)
            assert points == weight + int(burst)
            assert board.qualifies_for_post(positive_points=points, net_points=points) == (burst and weight == 5)
    entry = MagicMock(guild_id=222, channel_id=123, message_id=456, net_points=6)
    assert build_content(entry, board).startswith('**6 <:common_egg:1487504164119380170>**')


async def test_explicit_emoji_host_survives_feature_changes(guild_pair, monkeypatch):
    primary, secondary = guild_pair
    monkeypatch.setattr(config, 'bot', BotConfig(name='Nova', welcome_message='hi', emoji_guild_id=222))
    monkeypatch.setattr(config, 'theme', MagicMock(save=AsyncMock()))
    guild = MagicMock()
    lookup = MagicMock(return_value=guild)
    monkeypatch.setattr(router.bot, 'get_guild', lookup)
    for name, count in [('egg', 5), ('progress', 6)]:
        result = {str(n): MagicMock(id=n + 1) for n in range(count)}
        monkeypatch.setattr(f'nova_core.eggs.emojis.ensure_{name}_emojis', AsyncMock(return_value=result))
    for enabled in (True, False):
        primary.eggs = secondary.ccboard.enabled = enabled
        if enabled:
            from nova_core.client.events import _sync_host_emojis

            await _sync_host_emojis()
        else:
            await router.ops_trigger_emoji_sync()
        lookup.assert_called_with(222)
        assert len(config.theme.egg_emojis) == 5
        assert len(config.theme.progress_emojis) == 6
    config.bot.emoji_guild_id = 111
    assert config.emoji_host() == 111
    config.bot.emoji_guild_id = 333
    assert config.emoji_host() is None


async def test_automatic_calendar_rejects_manual_paths(guild_pair, monkeypatch):
    from fastapi import HTTPException

    from attu_models.documents import GregorianCalendar
    from nova_core.client.calendar import move_epoch
    from nova_core.commands import marker, time, year
    from nova_core.tasks import nova_year

    _, cfg = guild_pair
    cfg.gregorian = GregorianCalendar(timezone='America/New_York', initial_year=2026)
    ctx = MagicMock(guild=MagicMock(id=222), respond=AsyncMock())
    for command, args in [(time.time_advance, ()), (time.time_pause, ()), (time.time_resume, ()), (time.time_dilate, (3,)), (marker.marker_set, (2025, 1)), (marker.marker_clear, (2025, None)), (marker.marker_save, (2025, 'https://discord.com/channels/222/1/2', False)), (year.year_link, (2025, None))]:
        await command.callback(ctx, *args)
        assert ctx.respond.await_args.kwargs['ephemeral']
        ctx.respond.reset_mock()
    with pytest.raises(ValueError, match='calendar boundaries are fixed'):
        await move_epoch(7, 222)
    with pytest.raises(HTTPException) as blocked:
        await router.ops_trigger_year_links(router.TriggerYearLinksRequest(guild_id=222))
    assert blocked.value.status_code == 409
    cfg.channels.year_links = 123
    client = MagicMock()
    monkeypatch.setattr(nova_year, 'bot', client)
    wiki = MagicMock()
    monkeypatch.setattr('nova_core.wiki.get_wiki', wiki)
    await nova_year.job_construct_year_links(222)
    await nova_year.update_wiki_year(222, 2027)
    client.get_guild.assert_not_called()
    wiki.assert_not_called()
    await year.year_check.callback(ctx, 2028)
    assert '2028 AD has 366 days' in ctx.respond.await_args.args[0]
    await year.year_search.callback(ctx, 2028)
    assert 'after:2028-01-01 before:2029-01-01' in ctx.respond.await_args.args[0]
