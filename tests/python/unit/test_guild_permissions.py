# SPDX-License-Identifier: Apache-2.0
"""tests.unit.test_guild_permissions | offline permission checks with pycord channel overrides."""

from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from attu_models.permissions import PermissionTargets
from nova_core.bridge.permissions import audit_permissions


pytestmark = pytest.mark.unit


def make_inventory(deny=False, *, extra_permissions=0):
    state = MagicMock()
    state.self_id = state.user.id = state.store_user.return_value.id = 222
    state.http.get_active_threads = AsyncMock(return_value={'threads': [], 'members': []})
    override = {'id': '222', 'type': 1, 'deny': str(discord.Permissions(send_messages=True).value), 'allow': '0'}
    data = {
        'id': '111',
        'name': 'Guild',
        'owner_id': '999',
        'roles': [{'id': '111', 'name': '@everyone', 'colors': {'primary_color': 0}, 'permissions': str(discord.Permissions.all_channel().value | extra_permissions)}],
        'members': [{'user': {'id': '222'}, 'roles': [], 'flags': 0}],
        'channels': [{'type': 0, 'name': 'marker', 'id': str(i), 'position': i, 'permission_overwrites': [override] if deny and i == 337 else []} for i in range(331, 338)],
    }
    state.http.get_all_guild_channels = AsyncMock(return_value=data['channels'])
    return discord.Guild(data=data, state=state)


async def test_marker_override_and_clean_rerun():
    targets = PermissionTargets(guild_id='111', markers=[str(i) for i in range(331, 338)])
    guild = make_inventory(True)
    result = await audit_permissions(guild, targets)
    assert not result['ok']
    assert [(c['target_id'], c['detail']) for c in result['checks'] if c['status'] == 'missing'] == [('337', 'grant send_messages')]
    assert [call[0] for call in guild._state.http.method_calls] == ['get_all_guild_channels', 'get_active_threads']
    assert (await audit_permissions(make_inventory(), targets))['ok']


async def test_disabled_game_independent_host_and_private_logs():
    result = await audit_permissions(make_inventory(), PermissionTargets(guild_id='111', emoji_host=True, logs='331', bot_color='111', welcome='9999'))
    rows = {(c['feature'], c['status']) for c in result['checks']}
    assert {('eggs', 'skipped'), ('emoji hosting', 'missing'), ('moderation', 'missing'), ('role color', 'missing'), ('welcome', 'unknown')} <= rows
    assert not result['ok']


async def test_unresolved_thread_and_parent_exclusion():
    guild = MagicMock(spec=discord.Guild)
    guild.id = 111
    guild.unavailable = False
    guild.channels = make_inventory().channels
    guild.fetch_channels = AsyncMock(return_value=guild.channels)
    guild.channels[0] = MagicMock(spec=discord.TextChannel, id=331, guild=guild)
    thread = MagicMock(spec=discord.Thread)
    thread.id = 444
    thread.guild = guild
    thread.parent_id = 331
    thread.parent = guild.channels[0]
    thread.is_private.return_value = True
    thread.me = None
    thread.members = []
    thread.parent.permissions_for.return_value = discord.Permissions(view_channel=True, read_message_history=True)
    guild.active_threads = AsyncMock(return_value=[thread])
    assert not (await audit_permissions(guild, PermissionTargets(guild_id='111')))['ok']
    targets = PermissionTargets(guild_id='111', excluded=['331'])
    result = await audit_permissions(guild, targets)
    assert result['ok']
    assert {c['target_id'] for c in result['checks'] if c['feature'] == 'history' and c['status'] == 'skipped'} == {'331', '444'}
    guild.active_threads.side_effect = discord.Forbidden(MagicMock(status=403), 'unavailable')
    guild.threads = []
    assert not (await audit_permissions(guild, targets))['ok']
    guild.unavailable = True
    assert not (await audit_permissions(guild, targets))['ok']
    with pytest.raises(ValueError, match='guild mismatch'):
        await audit_permissions(guild, PermissionTargets(guild_id='999'))


async def test_incomplete_channel_inventory_blocks_even_with_cached_passes():
    guild = make_inventory()
    guild._state.http.get_all_guild_channels.side_effect = discord.InvalidData('unsupported channel type')
    result = await audit_permissions(guild, PermissionTargets(guild_id='111', welcome='331'))
    assert not result['ok']
    assert result['counts']['unknown'] == 1
    assert any(row['feature'] == 'welcome' and row['status'] == 'pass' for row in result['checks'])


@pytest.mark.parametrize(('managed', 'above'), [(True, False), (False, True)])
async def test_color_role_must_be_editable(managed, above):
    guild = MagicMock(spec=discord.Guild, id=111, unavailable=False)
    guild.channels = make_inventory().channels
    guild.fetch_channels = AsyncMock(return_value=guild.channels)
    guild.active_threads = AsyncMock(return_value=[])
    role = guild.get_role.return_value
    role.managed = managed
    role.is_default.return_value = False
    role.__ge__.return_value = above
    result = await audit_permissions(guild, PermissionTargets(guild_id='111', bot_color='555'))
    assert not result['ok']
    assert any(row['feature'] == 'role color' and row['status'] == 'missing' for row in result['checks'])


@pytest.mark.parametrize(('bits', 'hosting', 'logo'), [(1 << 43, 'pass', 'missing'), (1 << 30, 'missing', 'pass'), (1 << 3, 'pass', 'pass')])
async def test_emoji_creation_and_logo_management_are_separate(bits, hosting, logo):
    guild = make_inventory(extra_permissions=bits)
    report = await audit_permissions(guild, PermissionTargets(guild_id='111', emoji_host=True, rotate_logo_emoji=True))
    checks = {row['feature']: row for row in report['checks']}
    assert checks['emoji hosting']['status'] == hosting
    assert checks['logo emoji']['status'] == logo
    if hosting == 'missing':
        assert checks['emoji hosting']['detail'] == 'grant Create Expressions'
