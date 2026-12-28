# SPDX-License-Identifier: Apache-2.0
"""tests.python.unit.test_commands_stars | unit tests for stars command helper functions."""

from unittest.mock import AsyncMock, MagicMock, patch

import discord

from nova_core.commands.stars import _cc_top_messages_embed, _find_response, _leaderboard_embed, _show_random_message
from tests.conftest import test_guild


# --- constants ---

sb_channel = 4000000001
msg_channel = 4000000002
author_a = 100000001


class TestLeaderboardEmbed:
    async def test_empty_rows(self, mock_ctx_factory):
        """responds ephemeral with 'no data yet' when rows list is empty."""
        ctx = mock_ctx_factory()
        await _leaderboard_embed(ctx, [], 'total_stars', 'stars received', 'Most Stars Received')

        assert len(ctx._responses) == 1
        assert 'no data yet' in ctx._responses[0]['args'][0]
        assert ctx._responses[0]['kwargs'].get('ephemeral') is True

    async def test_formatting(self, mock_ctx_factory):
        """formats rows as numbered list with user mentions and values."""
        ctx = mock_ctx_factory()
        rows = [
            {'_id': 111, 'total_stars': 50},
            {'_id': 222, 'total_stars': 30},
            {'_id': 333, 'total_stars': 10},
        ]
        await _leaderboard_embed(ctx, rows, 'total_stars', 'stars received', 'Most Stars Received')

        assert len(ctx._responses) == 1
        embed = ctx._responses[0]['kwargs']['embed']
        assert isinstance(embed, discord.Embed)
        assert embed.title == 'Most Stars Received'
        desc = embed.description
        assert desc is not None
        assert '**1.** <@111> - **50** stars received' in desc
        assert '**2.** <@222> - **30** stars received' in desc
        assert '**3.** <@333> - **10** stars received' in desc

    async def test_truncates_at_page_size(self, mock_ctx_factory):
        """only displays up to _PAGE_SIZE entries."""
        ctx = mock_ctx_factory()
        rows = [{'_id': i, 'total_stars': 100 - i} for i in range(15)]
        await _leaderboard_embed(ctx, rows, 'total_stars', 'stars', 'Leaderboard')

        embed = ctx._responses[0]['kwargs']['embed']
        lines = embed.description.strip().split('\n')
        assert len(lines) == 10  # _PAGE_SIZE


# --- _resolve_recheck_target ---


class TestShowRandomMessageCCBoardRouting:
    async def test_routes_to_ccboard_when_enabled(self, mock_ctx_factory, make_guild):
        """when ccboard.enabled=True, calls _show_ccboard_random instead of legacy path."""
        from nova_core.config import GuildCCBoard

        gc = make_guild(guild_id=test_guild)
        gc.ccboard = GuildCCBoard(enabled=True, channel_id=sb_channel, emojis={'⭐': 1}, threshold=2, points_label='stars')

        ctx = mock_ctx_factory(guild_id=test_guild)

        with patch('nova_core.commands.stars._show_ccboard_random', new_callable=AsyncMock) as mock_cc:
            await _show_random_message(ctx)

        mock_cc.assert_called_once()

    async def test_ccboard_random_no_match_responds_ephemeral(self, mock_ctx_factory, make_guild):
        """ccboard path: no matching entry -> 'no messages found' response."""
        from nova_core.config import GuildCCBoard

        gc = make_guild(guild_id=test_guild)
        gc.ccboard = GuildCCBoard(enabled=True, channel_id=sb_channel, emojis={'⭐': 1}, threshold=2, points_label='stars')

        ctx = mock_ctx_factory(guild_id=test_guild)
        mock_entry_repo = AsyncMock()
        mock_entry_repo.get_random = AsyncMock(return_value=None)

        with patch('nova_core.commands.stars._get_entry_repo', return_value=mock_entry_repo):
            await _show_random_message(ctx)

        assert 'no messages found' in ctx._responses[0]['args'][0]
        assert ctx._responses[0]['kwargs'].get('ephemeral') is True

    async def test_ccboard_not_initialized_responds_ephemeral(self, mock_ctx_factory, make_guild):
        """ccboard path: entry repo not initialized -> "ccboard isn't ready yet" response."""
        from nova_core.config import GuildCCBoard

        gc = make_guild(guild_id=test_guild)
        gc.ccboard = GuildCCBoard(enabled=True, channel_id=sb_channel, emojis={'⭐': 1}, threshold=2, points_label='stars')

        ctx = mock_ctx_factory(guild_id=test_guild)

        with patch('nova_core.commands.stars._get_entry_repo', side_effect=RuntimeError('not initialized')):
            await _show_random_message(ctx)

        assert "ccboard isn't ready yet" in ctx._responses[0]['args'][0]
        assert ctx._responses[0]['kwargs'].get('ephemeral') is True


# --- _cc_top_messages_embed ---


class TestCCTopMessagesEmbed:
    async def test_empty_entries_responds_ephemeral(self, mock_ctx_factory):
        """responds ephemeral when entries list is empty."""
        ctx = mock_ctx_factory(guild_id=test_guild)
        await _cc_top_messages_embed(ctx, [], test_guild, 'Top Messages')

        assert 'no data yet' in ctx._responses[0]['args'][0]
        assert ctx._responses[0]['kwargs'].get('ephemeral') is True

    async def test_formats_jump_url_and_stars(self, mock_ctx_factory):
        """formats entries as numbered list with jump urls and star counts."""
        ctx = mock_ctx_factory(guild_id=test_guild)
        entry = MagicMock()
        entry.channel_id = 4000000001
        entry.message_id = 5001
        entry.net_points = -7

        await _cc_top_messages_embed(ctx, [entry], test_guild, 'Top Messages')

        embed = ctx._responses[0]['kwargs']['embed']
        desc = embed.description
        assert str(5001) in desc
        assert '**-7** stars' in desc


# --- ccboard leaderboard routing ---


class TestLeaderboardCCBoardRouting:
    async def test_most_stars_routes_to_ccboard_entry_repo(self, mock_ctx_factory, make_guild):
        """most-stars uses entry_repo.leaderboard_most_stars when ccboard.enabled=True."""
        from nova_core.config import GuildCCBoard

        gc = make_guild(guild_id=test_guild)
        gc.ccboard = GuildCCBoard(enabled=True, channel_id=sb_channel, emojis={'⭐': 1}, threshold=2, points_label='stars')

        ctx = mock_ctx_factory(guild_id=test_guild)
        mock_entry_repo = AsyncMock()
        mock_entry_repo.leaderboard_most_stars = AsyncMock(return_value=[])

        with patch('nova_core.commands.stars._get_entry_repo', return_value=mock_entry_repo):
            from nova_core.commands.stars import stars_most_stars

            await stars_most_stars(ctx)

        mock_entry_repo.leaderboard_most_stars.assert_called_once()

    async def test_most_given_routes_to_reaction_repo(self, mock_ctx_factory, make_guild):
        """most-given uses reaction_repo.leaderboard_most_given when ccboard.enabled=True."""
        from nova_core.config import GuildCCBoard

        gc = make_guild(guild_id=test_guild)
        gc.ccboard = GuildCCBoard(enabled=True, channel_id=sb_channel, emojis={'⭐': 1}, threshold=2, points_label='stars')

        ctx = mock_ctx_factory(guild_id=test_guild)
        mock_reaction_repo = AsyncMock()
        mock_reaction_repo.leaderboard_most_given = AsyncMock(return_value=[])

        with patch('nova_core.commands.stars._get_cc_reaction_repo', return_value=mock_reaction_repo):
            from nova_core.commands.stars import stars_most_given

            await stars_most_given(ctx)

        mock_reaction_repo.leaderboard_most_given.assert_called_once()

    async def test_top_messages_ccboard_only(self, mock_ctx_factory, make_guild):
        """top-messages returns ephemeral when ccboard is disabled."""
        make_guild(guild_id=test_guild)
        ctx = mock_ctx_factory(guild_id=test_guild)

        from nova_core.commands.stars import stars_top_messages

        await stars_top_messages(ctx)

        assert 'ccboard is disabled' in ctx._responses[0]['args'][0]
        assert ctx._responses[0]['kwargs'].get('ephemeral') is True

    async def test_top_messages_calls_entry_repo_when_enabled(self, mock_ctx_factory, make_guild):
        """top-messages calls leaderboard_top_messages when ccboard.enabled=True."""
        from nova_core.config import GuildCCBoard

        gc = make_guild(guild_id=test_guild)
        gc.ccboard = GuildCCBoard(enabled=True, channel_id=sb_channel, emojis={'⭐': 1}, threshold=2, points_label='stars')

        ctx = mock_ctx_factory(guild_id=test_guild)
        mock_entry_repo = AsyncMock()
        mock_entry_repo.leaderboard_top_messages = AsyncMock(return_value=[])

        with patch('nova_core.commands.stars._get_entry_repo', return_value=mock_entry_repo):
            from nova_core.commands.stars import stars_top_messages

            await stars_top_messages(ctx)

        mock_entry_repo.leaderboard_top_messages.assert_called_once()


# --- ccboard routing for stars_find ---


def test_find_response():
    details = {'link': 'url', 'net': -1, 'add': 2, 'partial': True, 'status': 'post refresh queued'}
    assert _find_response(details) == '<url>\n-1 point · added 2 votes · partial check, kept unverified votes · post refresh queued'
    assert _find_response(details, 'unavailable') == '<url>\nunavailable'


class TestFindCCBoardRouting:
    async def test_find_invalid_link_responds_ephemeral(self, mock_ctx_factory):
        """invalid link responds ephemeral saying it does not look like a discord message link."""
        ctx = mock_ctx_factory(guild_id=test_guild)

        from nova_core.commands.stars import stars_find

        await stars_find(ctx, 'not-a-link')

        assert 'does not look like a discord message link' in ctx._responses[0]['args'][0]
        assert ctx._responses[0]['kwargs'].get('ephemeral') is True


async def test_paused_ccboard_find(mock_ctx_factory, public_channels, make_guild):
    from nova_core.commands.stars import stars_find

    make_guild().ccboard.enabled = False
    ctx = mock_ctx_factory(guild_id=test_guild)
    await stars_find(ctx, f'https://discord.com/channels/{test_guild}/{msg_channel}/5001')
    assert ctx._responses[0]['args'][0] == 'ccboard is disabled here'
    assert ctx._responses[0]['kwargs']['ephemeral']


async def test_find_public_followup_after_private_defer(mock_ctx_factory):
    """exercise real pycord followup routing with only webhook transport replaced."""
    from nova_core.commands.stars import _publish_result

    ctx = mock_ctx_factory()
    interaction = ctx.interaction
    interaction.response.is_done.return_value = True
    interaction.followup.send = AsyncMock()
    ctx.respond = discord.Interaction.respond.__get__(interaction)
    events = MagicMock()
    events.attach_mock(interaction.edit_original_response, 'finish')
    events.attach_mock(interaction.followup.send, 'publish')
    events.attach_mock(interaction.delete_original_response, 'cleanup')
    await _publish_result(ctx, '10 points')
    assert [call[0] for call in events.mock_calls] == ['finish', 'publish', 'cleanup']
    assert interaction.followup.send.await_args.kwargs['ephemeral'] is False
    assert interaction.followup.send.await_args.kwargs['allowed_mentions'].to_dict()['parse'] == []


async def test_find_partial_result_stays_private(mock_ctx_factory, make_guild):
    from nova_core.ccboard.auditor import PassResult
    from nova_core.commands.stars import _find_ccboard

    make_guild(guild_id=test_guild)
    ctx = mock_ctx_factory(guild_id=test_guild)
    result = PassResult(kind='reconcile_entry', dry_run=False, details={'partial': True, 'net': 1, 'status': 'post refresh queued'})
    with patch('nova_core.ccboard.reconcile.reconcile_link', return_value=result):
        await _find_ccboard(ctx, 'link')
    ctx.defer.assert_awaited_once_with(ephemeral=True)
    assert 'partial check' in ctx.interaction.edit_original_response.await_args.kwargs['content']
    ctx.respond.assert_not_awaited()
