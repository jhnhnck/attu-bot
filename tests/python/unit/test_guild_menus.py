# SPDX-License-Identifier: Apache-2.0
"""tests.unit.test_guild_menus | offline command registration against installed pycord."""

import importlib
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import httpx
import pytest

from attu_wiki.client import WikiClient
from nova_core import ccboard, client, starboard
from nova_core.client.core import config
from nova_core.client.menus import CommandMenus
from nova_core.loader import FeatureContext


pytestmark = pytest.mark.unit


@pytest.fixture
async def setup_menus(guild_pair, monkeypatch):
    from nova_core.config import WikiProfile

    primary, secondary = guild_pair
    monkeypatch.setattr(config, 'wiki_profiles', {'attu': WikiProfile(guild_id=111, endpoint='https://attuproject.org/', user='u', key='k', page='Home')})
    bot = discord.Bot(intents=discord.Intents.none(), auto_sync_commands=False)
    bot._connection.user = MagicMock(id=555)
    monkeypatch.setattr(client.command_ping, 'id', None)
    with patch.object(client, 'bot', bot):
        client._register_core_commands()
        for extension in client.extensions_list:
            importlib.import_module(extension).setup(bot)
    with patch.object(starboard, 'init_repos'), patch.object(ccboard, 'init_repos'):
        FeatureContext(bot, MagicMock(), MagicMock(), MagicMock()).load_all(['nova_core.starboard', 'nova_core.ccboard'])
    calls = []

    async def register(app, guild, commands):
        calls.append(guild)
        return [dict(command, guild_id=str(guild) if guild else None, id=str((guild or 0) * 100 + index + 1)) for index, command in enumerate(commands)]

    async def replace_globals(app, commands):
        return await register(app, None, commands)

    bot.http.upsert_global_command = AsyncMock(return_value={'id': '1'})
    bot.http.bulk_upsert_guild_commands = AsyncMock(side_effect=register)
    bot.http.bulk_upsert_global_commands = AsyncMock(side_effect=replace_globals)
    return CommandMenus(bot, config), primary, secondary, calls


async def test_guild_menus_use_independent_children_and_preserve_attu(setup_menus):
    menus, primary, secondary, calls = setup_menus
    bot = menus.client
    await menus.connect()
    assert bot.all_commands['1'].name == 'ping'
    await menus.sync()
    assert calls == [111, 222, None]
    assert not menus.applied[222]
    baseline = json.loads((Path(__file__).parents[2] / 'fixtures/attu-commands.json').read_text())
    ping = baseline.pop('ping')
    assert {cmd['name']: cmd for cmd in menus.applied[primary.id]} == baseline
    assert [cmd['name'] for cmd in menus.applied[None]] == [ping['name']]
    secondary.year_lookup = True
    await menus.sync()
    assert calls == [111, 222, None, 222]
    assert [cmd['name'] for cmd in menus.applied[222]] == ['year']
    year = next(cmd for cmd in bot.pending_application_commands if cmd.guild_ids == [222])
    assert [child.name for child in year.subcommands] == ['check']
    assert year.subcommands[0].parent is year
    assert {cmd['name']: cmd for cmd in menus.applied[111]} == baseline
    assert bot.all_commands[year.id] is year
    secondary.year_lookup = False
    await menus.sync()
    assert year.id not in bot.all_commands
    assert not any(cmd.guild_ids == [222] for cmd in bot.pending_application_commands)
    await menus.sync()
    assert calls == [111, 222, None, 222, 222]


async def test_incomplete_attu_response_keeps_global_commands(setup_menus):
    menus, _, _, _ = setup_menus
    await menus.connect()
    bot = menus.client
    bot.http.bulk_upsert_guild_commands.side_effect = None
    bot.http.bulk_upsert_guild_commands.return_value = []
    with pytest.raises(RuntimeError, match='unexpected command'):
        await menus.sync()
    bot.http.bulk_upsert_global_commands.assert_not_called()
    assert bot.all_commands['1'].name == 'ping'
    assert not menus.applied


async def test_wiki_subpath_transport(respx_mock):
    action = respx_mock.get('https://example.invalid/w/api.php').mock(return_value=httpx.Response(200, json={'parse': {'wikitext': 'fixture'}}))
    search = respx_mock.get('https://example.invalid/w/rest.php/v1/search/page').mock(return_value=httpx.Response(200, json={'pages': []}))
    wiki = WikiClient('https://example.invalid/w/', 'offline-fixture')
    try:
        assert await wiki.pages.get('Sample') == 'fixture'
        assert await wiki.search.search('Sample', 2) == []
        assert action.called
        assert search.called
    finally:
        await wiki.close()


async def test_reload_retries_failed_registration(setup_menus, monkeypatch):
    from fastapi import HTTPException

    from nova_core.bridge import router
    from nova_core.client import menus as module

    menus, _, secondary, _ = setup_menus
    await menus.sync()
    monkeypatch.setattr(module, 'menus', menus)
    monkeypatch.setattr(router.bot, '_bot_initialized', True)
    monkeypatch.setattr(config, 'load_guild', AsyncMock(return_value=True))
    secondary.year_lookup = True
    request = router.ReloadRequest(signal_type='guild', guild_id=secondary.id)
    http = menus.client.http
    with patch.object(http, 'bulk_upsert_guild_commands', side_effect=TimeoutError), pytest.raises(HTTPException) as error:
        await router.reload_config(request)
    assert error.value.status_code == 503
    assert not any(cmd.guild_ids == [222] for cmd in menus.client.pending_application_commands)
    await router.reload_config(request)
    assert any(cmd.guild_ids == [222] for cmd in menus.client.pending_application_commands)


async def test_playground_board_menu_excludes_maintenance_and_eggs(setup_menus):
    menus, primary, secondary, _ = setup_menus
    secondary.ccboard.enabled = True
    await menus.connect()
    await menus.sync()
    (board,) = menus.applied[secondary.id]
    assert board['name'] == 'stars'
    primary_board = next(cmd for cmd in menus.applied[primary.id] if cmd['name'] == 'stars')
    names = {child['name'] for child in primary_board['options']}
    assert 'find' in names
    assert 'recheck' not in names
    assert {child['name'] for child in board['options']} == {'random', 'lost', 'leaderboard', 'blame'}
    primary.eggs = False
    secondary.ccboard.enabled = False
    await menus.sync()
    assert not menus.applied[secondary.id]
    assert not {'egg', 'eggs'}.intersection(cmd['name'] for cmd in menus.applied[primary.id])


async def test_secondary_wiki_has_only_reads(setup_menus):
    from attu_models.wiki import WIKIPEDIA, WikiSettings

    menus, first, second, _ = setup_menus
    second.wiki = WikiSettings(endpoint=WIKIPEDIA)
    await menus.connect()
    await menus.sync()
    (wiki,) = menus.applied[second.id]
    assert {child['name'] for child in wiki['options']} == {'lookup', 'random'}
    primary = next(cmd for cmd in menus.applied[first.id] if cmd['name'] == 'wiki')
    assert 'block' in {child['name'] for child in primary['options']}


async def test_calendar_menu(setup_menus):
    from attu_models.documents import GregorianCalendar

    menus, _, second, _ = setup_menus
    second.gregorian = GregorianCalendar(timezone='America/New_York', initial_year=2026)
    second.year_lookup = True
    await menus.sync()
    secondary = {cmd['name']: cmd for cmd in menus.applied[222]}
    assert set(secondary) == {'year', 'remind'}
    assert {child['name'] for child in secondary['year']['options']} == {'check', 'search'}
    for guild, maximum in [(111, 30), (222, 31)]:
        group = next(cmd for cmd in menus.applied[guild] if cmd['name'] == 'remind')
        add = next(child for child in group['options'] if child['name'] == 'add')
        assert next(opt for opt in add['options'] if opt['name'] == 'day')['max_value'] == maximum
