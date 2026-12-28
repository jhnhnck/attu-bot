# SPDX-License-Identifier: Apache-2.0
"""tests.python.unit.test_util | compensation tests for permission predicate functions."""

from unittest.mock import MagicMock

import discord

from nova_core.client.util import has_announcements_role, is_authorized_guild, is_bot_owner
from tests.conftest import test_guild, test_user


_ROLE_ID = 111222333444


# --- is_bot_owner ---


class TestIsBotOwner:
    def test_returns_true_for_owner(self, mock_ctx_factory):
        from nova_core.client.core import config

        config.owner_ids.add(test_user)
        ctx = mock_ctx_factory(user_id=test_user)
        assert is_bot_owner(ctx) is True

    def test_returns_false_for_non_owner(self, mock_ctx_factory):
        from nova_core.client.core import config

        config.owner_ids.add(test_user)
        ctx = mock_ctx_factory(user_id=test_user + 1)
        assert is_bot_owner(ctx) is False

    def test_returns_false_when_owner_ids_empty(self, mock_ctx_factory):
        ctx = mock_ctx_factory(user_id=test_user)
        assert is_bot_owner(ctx) is False


# --- is_authorized_guild ---


class TestIsAuthorizedGuild:
    def test_returns_true_for_authorized_guild(self, mock_ctx_factory, guild):
        # guild fixture registers test_guild in config.authorized_guilds
        ctx = mock_ctx_factory()
        assert is_authorized_guild(ctx) is True

    def test_returns_false_for_unauthorized_guild(self, mock_ctx_factory):
        ctx = mock_ctx_factory(guild_id=test_guild + 1)
        assert is_authorized_guild(ctx) is False


# --- has_announcements_role ---


class TestHasAnnouncementsRole:
    def test_returns_true_for_member_with_role(self, mock_ctx_factory, make_guild):
        gc = make_guild()
        gc.roles.announcements = _ROLE_ID

        role = MagicMock()
        role.id = _ROLE_ID

        ctx = mock_ctx_factory()
        ctx.author = MagicMock(spec=discord.Member)
        ctx.author.roles = [role]

        assert has_announcements_role(ctx) is True

    def test_returns_false_for_member_without_role(self, mock_ctx_factory, make_guild):
        gc = make_guild()
        gc.roles.announcements = _ROLE_ID

        ctx = mock_ctx_factory()
        ctx.author = MagicMock(spec=discord.Member)
        ctx.author.roles = []

        assert has_announcements_role(ctx) is False

    def test_returns_false_when_role_unconfigured(self, mock_ctx_factory, guild):
        # default GuildRoles has announcements=0; predicate returns False early
        ctx = mock_ctx_factory()
        assert has_announcements_role(ctx) is False

    def test_returns_false_for_unauthorized_guild(self, mock_ctx_factory):
        # guild not in config at all; config.guild() raises; predicate catches and returns False
        ctx = mock_ctx_factory(guild_id=test_guild + 1)
        assert has_announcements_role(ctx) is False

    def test_returns_false_for_non_member_author(self, mock_ctx_factory, make_guild):
        # author is not a discord.Member (e.g. a User) - isinstance check fails
        gc = make_guild()
        gc.roles.announcements = _ROLE_ID

        ctx = mock_ctx_factory()
        # ctx.author is a plain MagicMock (no spec), so isinstance(author, discord.Member) is False
        assert has_announcements_role(ctx) is False


# --- shift_hue ---


class TestShiftHue:
    def test_shifts_color(self):
        from nova_core.client.util import shift_hue

        result = shift_hue('#ff0000')
        assert result != '#ff0000'
        assert result.startswith('#')
        assert len(result) == 7

    def test_360_degree_shift_is_identity(self):
        from nova_core.client.util import shift_hue

        # 360-degree shift is a no-op for hue; with round() the integer values are stable
        assert shift_hue('#ff0000', degrees=360.0) == '#ff0000'
        assert shift_hue('#00ffff', degrees=360.0) == '#00ffff'


def test_current_command_rejects_stale_and_foreign_callbacks(guild_pair):
    from nova_core.client.util import is_current_command

    first, second = guild_pair
    ctx = MagicMock(guild=second)
    ctx.command.name = 'year'
    ctx.command.guild_ids = [222]
    ctx.command.id = '42'
    ctx.interaction.data = {'id': '42', 'options': [{'name': 'check'}]}
    assert not is_current_command(ctx)
    second.year_lookup = True
    assert is_current_command(ctx)
    ctx.interaction.data['options'][0]['name'] = 'link'
    assert not is_current_command(ctx)
    ctx.guild = first
    assert not is_current_command(ctx)
    ctx.command.guild_ids = [111]
    assert is_current_command(ctx)
    ctx.command.id = '43'
    assert not is_current_command(ctx)
    ctx.command.name = 'ping'
    ctx.command.guild_ids = None
    assert is_current_command(ctx)


def test_community_command_gates(guild_pair):
    from nova_core.client.util import is_current_command

    primary, secondary = guild_pair
    ctx = MagicMock(guild=secondary)
    ctx.command.guild_ids = [222]
    ctx.command.id = '42'
    ctx.command.name = 'stars'
    ctx.interaction.data = {'id': '42', 'options': [{'name': 'random'}]}
    assert not is_current_command(ctx)
    secondary.ccboard.enabled = True
    assert is_current_command(ctx)
    ctx.interaction.data['options'][0]['name'] = 'blame'
    assert is_current_command(ctx)
    secondary.ccboard.enabled = False
    assert not is_current_command(ctx)
    secondary.ccboard.enabled = True
    ctx.interaction.data['options'][0]['name'] = 'find'
    ctx.author.guild_permissions.administrator = True
    assert not is_current_command(ctx)
    ctx.guild = primary
    ctx.command.guild_ids = [111]
    for name in ('stars', 'color', 'pong', 'version'):
        ctx.command.name = name
        ctx.author.guild_permissions.administrator = False
        assert not is_current_command(ctx)
        ctx.author.guild_permissions.administrator = True
        assert is_current_command(ctx)
    ctx.command.name = 'eggs'
    assert is_current_command(ctx)
    primary.eggs = False
    assert not is_current_command(ctx)


def test_current_wiki_command_gates(guild_pair, monkeypatch):
    from attu_models.wiki import WIKIPEDIA, WikiSettings
    from nova_core.client.core import config
    from nova_core.client.util import is_current_command
    from nova_core.config import WikiProfile

    first, second = guild_pair
    monkeypatch.setattr(config, 'wiki_profiles', {'attu': WikiProfile(guild_id=111, user='u', key='k', page='p', endpoint='https://attuproject.org/')})
    ctx = MagicMock(guild=second)
    ctx.command.name = 'wiki'
    ctx.command.guild_ids = [222]
    ctx.command.id = '42'
    ctx.interaction.data = {'id': '42', 'options': [{'name': 'lookup'}]}
    assert not is_current_command(ctx)
    second.wiki = WikiSettings(endpoint=WIKIPEDIA)
    assert is_current_command(ctx)
    ctx.interaction.data['options'][0]['name'] = 'block'
    ctx.author.guild_permissions.administrator = True
    assert not is_current_command(ctx)
    ctx.guild = first
    ctx.command.guild_ids = [111]
    assert is_current_command(ctx)
    ctx.author.guild_permissions.administrator = False
    assert not is_current_command(ctx)


def test_calendar_commands(guild_pair):
    from unittest.mock import MagicMock

    from attu_models.documents import GregorianCalendar
    from nova_core.client.util import _command_enabled

    _, cfg = guild_pair
    cfg.year_lookup = True
    ctx = MagicMock()
    ctx.interaction.data = {'options': [{'name': 'search'}]}
    for enabled in (False, True):
        cfg.gregorian = GregorianCalendar(timezone='America/New_York', initial_year=2026) if enabled else None
        for name in ('year', 'remind'):
            assert _command_enabled(ctx, 222, name) is enabled
        for name in ('time', 'marker'):
            assert not _command_enabled(ctx, 222, name)
