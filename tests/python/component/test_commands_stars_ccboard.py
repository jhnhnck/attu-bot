# SPDX-License-Identifier: Apache-2.0
"""tests.python.component.test_commands_stars_ccboard | /stars random/lost/leaderboard against ccboard.

end-to-end tests using real EntryRepository + ReactionRepository. discord gateway
objects (bot, interaction) are faked; DB queries run against a live FerretDB.
"""

from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio

from attu_models import MessageAuthor, MessageContent, MessageDocument, MessageRefs
from nova_core.ccboard.documents import BoardEntryDocument, ReactionDocument
from nova_core.ccboard.repositories import EntryRepository, ReactionRepository
from nova_core.config import GuildCCBoard


pytestmark = pytest.mark.component

test_guild = 1234567890
ccboard_channel = 4000000020
msg_channel = 4000000021
author_a = 100000030
author_b = 100000031
author_c = 100000032
reactor_a = 200000030
reactor_b = 200000031

msg_id_a = 7771000001
msg_id_b = 7771000002
msg_id_c = 7771000003
board_post_a = 8881000001


def _snapshot(msg_id: int, author_id: int = author_a) -> MessageDocument:
    return MessageDocument(
        message_id=msg_id,
        guild_id=test_guild,
        channel_id=msg_channel,
        author=MessageAuthor(id=author_id, name='TestUser', bot=False),
        content=MessageContent(text=f'message {msg_id}'),
        refs=MessageRefs(),
        created_at=1704067200,
    )


def _entry(msg_id: int, author_id: int = author_a, *, positive_points: int = 3, net_points: int = 3, starboard_message_id: int | None = board_post_a) -> BoardEntryDocument:
    return BoardEntryDocument(
        message_id=msg_id,
        channel_id=msg_channel,
        guild_id=test_guild,
        author_id=author_id,
        positive_points=positive_points,
        net_points=net_points,
        starboard_message_id=starboard_message_id,
        snapshot=_snapshot(msg_id, author_id),
    )


@pytest_asyncio.fixture
async def cc_repos(component_db, make_guild, public_channels):
    """wire real ccboard repos into module singletons; guild has ccboard.enabled=True."""
    reaction_repo = ReactionRepository(component_db)
    entry_repo = EntryRepository(component_db)
    await reaction_repo.init_indexes()
    await entry_repo.init_indexes()

    cfg = make_guild(guild_id=test_guild)
    cfg.ccboard = GuildCCBoard(
        enabled=True,
        channel_id=ccboard_channel,
        emojis={'⭐': 1},
        super_bonus=0,
        threshold=2,
        points_label='stars',
    )

    import nova_core.ccboard as _ccboard

    _ccboard._reaction_repo = reaction_repo
    _ccboard._entry_repo = entry_repo

    yield {'entry': entry_repo, 'reaction': reaction_repo, 'cfg': cfg}

    _ccboard._reaction_repo = None
    _ccboard._entry_repo = None


class TestCCBoardStarsRandom:
    async def test_video_defers_and_tracks_the_original_display(self, cc_repos, mock_ctx_factory):
        from nova_core.commands.stars import stars_random

        entry = _entry(msg_id_a)
        entry.snapshot.content = MessageContent(text='', attachments=[{'filename': 'movie.MP4', 'size': 12}])
        await cc_repos['entry'].upsert(entry)
        ctx = mock_ctx_factory(guild_id=test_guild)
        ctx.guild.filesize_limit = 10
        ctx.interaction.edit_original_response = AsyncMock()
        await stars_random(ctx)
        ctx.defer.assert_awaited_once()
        assert ctx.interaction.edit_original_response.await_args.kwargs['embeds'][0].description == '*sent a video*'
        assert (await cc_repos['entry'].get(msg_id_a)).display_message_ids == [9999999999]

    async def test_random_returns_entry_with_board_post(self, cc_repos, mock_ctx_factory):
        """ccboard random: seeded entry with starboard_message_id appears in response."""
        await cc_repos['entry'].upsert(_entry(msg_id_a, positive_points=3, starboard_message_id=board_post_a))

        ctx = mock_ctx_factory(guild_id=test_guild)

        from nova_core.commands.stars import stars_random

        await stars_random(ctx)

        assert len(ctx._responses) == 1
        content = ctx._responses[0]['kwargs'].get('content', '')
        assert str(msg_id_a) in content
        assert content.startswith('**3 stars** | ')

    async def test_random_no_match_responds_ephemeral(self, cc_repos, mock_ctx_factory):
        """ccboard random: empty db -> 'no messages found' ephemeral."""
        ctx = mock_ctx_factory(guild_id=test_guild)

        from nova_core.commands.stars import stars_random

        await stars_random(ctx)

        assert len(ctx._responses) == 1
        assert 'no messages found' in ctx._responses[0]['args'][0]
        assert ctx._responses[0]['kwargs'].get('ephemeral') is True

    async def test_random_only_returns_entries_with_board_post(self, cc_repos, mock_ctx_factory):
        """ccboard random: entry without starboard_message_id is excluded."""
        # entry below threshold, no board post - should not be returned by random
        await cc_repos['entry'].upsert(_entry(msg_id_a, positive_points=1, starboard_message_id=None))

        ctx = mock_ctx_factory(guild_id=test_guild)

        from nova_core.commands.stars import stars_random

        await stars_random(ctx)

        assert 'no messages found' in ctx._responses[0]['args'][0]

    @pytest.mark.parametrize(('positive', 'net'), [(0, -6), (0, 0), (5, 5), (6, 0), (10, 10)])
    @pytest.mark.parametrize('posted', [True, False])
    async def test_board_link_alone_selects_random_or_lost(self, cc_repos, mock_ctx_factory, positive, net, posted):
        from nova_core.commands.stars import stars_lost, stars_random

        cfg = cc_repos['cfg'].ccboard
        cfg.threshold = 6
        cfg.negative_threshold = -6
        entry = _entry(msg_id_a, positive_points=positive, net_points=net, starboard_message_id=board_post_a if posted else None)
        await cc_repos['entry'].upsert(entry)
        for command, eligible in ((stars_random, posted), (stars_lost, not posted)):
            ctx = mock_ctx_factory(guild_id=test_guild)
            await command(ctx)
            response = ctx._responses[0]
            if eligible:
                assert str(msg_id_a) in response['kwargs']['content']
            else:
                assert response['kwargs']['ephemeral']
                assert 'no messages found' in response['args'][0]
                assert 'star' not in response['args'][0]

    async def test_random_appends_display_message_id(self, cc_repos, mock_ctx_factory):
        """ccboard random: response message id is appended to entry.display_message_ids."""
        await cc_repos['entry'].upsert(_entry(msg_id_a, positive_points=3, starboard_message_id=board_post_a))

        response_msg_id = 9999000001
        ctx = mock_ctx_factory(guild_id=test_guild)
        ctx.interaction.original_response = AsyncMock(return_value=MagicMock(id=response_msg_id, channel=MagicMock(id=msg_channel + 10)))

        from nova_core.commands.stars import stars_random

        await stars_random(ctx)

        updated = await cc_repos['entry'].get(msg_id_a)
        assert response_msg_id in updated.display_message_ids
        assert updated.display_locations[0].channel_id == msg_channel + 10

    async def test_lost_returns_below_threshold_entry(self, cc_repos, mock_ctx_factory):
        """ccboard lost: entry with positive_points=1 and no board post is returned."""
        await cc_repos['entry'].upsert(_entry(msg_id_b, positive_points=1, starboard_message_id=None))
        # also seed a random-eligible entry to confirm it's excluded
        await cc_repos['entry'].upsert(_entry(msg_id_a, positive_points=3, starboard_message_id=board_post_a))

        ctx = mock_ctx_factory(guild_id=test_guild)

        from nova_core.commands.stars import stars_lost

        await stars_lost(ctx)

        assert len(ctx._responses) == 1
        content = ctx._responses[0]['kwargs'].get('content', '')
        assert str(msg_id_b) in content
        updated = await cc_repos['entry'].get(msg_id_b)
        assert updated.display_locations[0].channel_id == ctx.channel.id
        assert str(msg_id_a) not in content

    async def test_lost_no_match_responds_ephemeral(self, cc_repos, mock_ctx_factory):
        """ccboard lost: no unposted entries -> 'no messages found'."""
        ctx = mock_ctx_factory(guild_id=test_guild)

        from nova_core.commands.stars import stars_lost

        await stars_lost(ctx)

        assert 'no messages found' in ctx._responses[0]['args'][0]
        assert ctx._responses[0]['kwargs'].get('ephemeral') is True


class TestCCBoardLeaderboards:
    async def test_most_stars_ranks_by_net_points(self, cc_repos, mock_ctx_factory):
        """ccboard most-stars ranks credited authors by sum of net points."""
        await cc_repos['entry'].upsert(_entry(msg_id_a, author_a, positive_points=3, net_points=3, starboard_message_id=board_post_a))
        await cc_repos['entry'].upsert(_entry(msg_id_b, author_a, positive_points=2, net_points=-4, starboard_message_id=board_post_a + 1))
        await cc_repos['entry'].upsert(_entry(msg_id_c, author_b, positive_points=1, net_points=1, starboard_message_id=board_post_a + 2))

        ctx = mock_ctx_factory(guild_id=test_guild)

        from nova_core.commands.stars import stars_most_stars

        await stars_most_stars(ctx)

        embed = ctx._responses[0]['kwargs']['embed']
        desc = embed.description
        assert f'<@{author_a}>' in desc
        assert f'<@{author_b}>' in desc
        assert desc.index(f'<@{author_b}>') < desc.index(f'<@{author_a}>')
        assert '**-1** stars received' in desc

    async def test_most_starred_ranks_by_message_count(self, cc_repos, mock_ctx_factory):
        """ccboard most-starred ranks by count of messages with a board post."""
        # author_a: 2 board posts; author_b: 1
        await cc_repos['entry'].upsert(_entry(msg_id_a, author_a, starboard_message_id=board_post_a))
        await cc_repos['entry'].upsert(_entry(msg_id_b, author_a, starboard_message_id=board_post_a + 1))
        await cc_repos['entry'].upsert(_entry(msg_id_c, author_b, starboard_message_id=board_post_a + 2))

        ctx = mock_ctx_factory(guild_id=test_guild)

        from nova_core.commands.stars import stars_most_starred

        await stars_most_starred(ctx)

        embed = ctx._responses[0]['kwargs']['embed']
        desc = embed.description
        assert desc.index(f'<@{author_a}>') < desc.index(f'<@{author_b}>')

    async def test_most_given_ranks_by_reactions_given(self, cc_repos, mock_ctx_factory):
        """ccboard most-given uses ReactionRepository; ranks by active positive reactions given."""

        def _rxn(user_id, msg_id, *, removed=False):
            return ReactionDocument(
                message_id=msg_id,
                user_id=user_id,
                guild_id=test_guild,
                author_id=author_a,
                emoji_str='⭐',
                is_super=False,
                point_value=1,
                reacted_at=1704067200,
                removed=removed,
                source_message_id=msg_id,
                source_channel_id=msg_channel,
            )

        await cc_repos['reaction'].upsert_active(_rxn(reactor_a, msg_id_a))
        await cc_repos['reaction'].upsert_active(_rxn(reactor_a, msg_id_b))
        await cc_repos['reaction'].upsert_active(_rxn(reactor_b, msg_id_c))

        ctx = mock_ctx_factory(guild_id=test_guild)

        from nova_core.commands.stars import stars_most_given

        await stars_most_given(ctx)

        embed = ctx._responses[0]['kwargs']['embed']
        desc = embed.description
        assert f'<@{reactor_a}>' in desc
        assert desc.index(f'<@{reactor_a}>') < desc.index(f'<@{reactor_b}>')

    async def test_top_messages_ranks_by_net_points(self, cc_repos, mock_ctx_factory):
        """ccboard top-messages ranks entries by net points with jump urls."""
        cc_repos['cfg'].ccboard.points_label = 'points'
        await cc_repos['entry'].upsert(_entry(msg_id_a, positive_points=5, net_points=-3, starboard_message_id=board_post_a))
        await cc_repos['entry'].upsert(_entry(msg_id_b, positive_points=2, net_points=2, starboard_message_id=board_post_a + 1))

        ctx = mock_ctx_factory(guild_id=test_guild)

        from nova_core.commands.stars import stars_top_messages

        await stars_top_messages(ctx)

        embed = ctx._responses[0]['kwargs']['embed']
        desc = embed.description
        assert '**-3** points' in desc
        assert str(msg_id_a) in desc
        assert str(msg_id_b) in desc
        assert desc.index(str(msg_id_b)) < desc.index(str(msg_id_a))

    async def test_leaderboard_empty_responds_ephemeral(self, cc_repos, mock_ctx_factory):
        """all leaderboards respond ephemeral with 'no data yet' when db is empty."""
        ctx = mock_ctx_factory(guild_id=test_guild)

        from nova_core.commands.stars import stars_most_stars

        await stars_most_stars(ctx)

        assert 'no data yet' in ctx._responses[0]['args'][0]
        assert ctx._responses[0]['kwargs'].get('ephemeral') is True

    async def test_top_messages_disabled_responds_ephemeral(self, cc_repos, mock_ctx_factory):
        """top-messages responds ephemeral when ccboard disabled."""
        cc_repos['cfg'].ccboard.enabled = False
        ctx = mock_ctx_factory(guild_id=test_guild)

        from nova_core.commands.stars import stars_top_messages

        await stars_top_messages(ctx)

        assert 'ccboard is disabled' in ctx._responses[0]['args'][0]
        assert ctx._responses[0]['kwargs'].get('ephemeral') is True


class TestCCBoardStarsFind:
    async def test_find_queues_refresh_without_resetting_settlement(self, cc_repos, mock_ctx_factory, tracked_sources):
        from nova_core.commands.stars import stars_find

        caller, link, _ = tracked_sources
        ctx = mock_ctx_factory(guild_id=test_guild)
        ctx.author = caller
        for _ in range(2):
            await stars_find(ctx, link)
            entry = await cc_repos['entry'].get(msg_id_a)
            assert entry.is_dirty
            assert entry.last_reaction_at == 0
            assert entry.net_points == 10
            assert ctx._responses[-1]['args'][0] == f'<https://discord.com/channels/{test_guild}/{ccboard_channel}/{board_post_a}>\n10 points · post refresh queued'


@pytest.mark.parametrize('command', ['stars_most_stars', 'stars_most_starred', 'stars_most_given'])
async def test_ccboard_display_names_on_leaderboards(cc_repos, mock_ctx_factory, command):
    from nova_core.commands import stars

    cfg = cc_repos['cfg'].ccboard
    cfg.account_links = {str(author_a): str(author_b)}
    cfg.display_names = {str(author_a): 'Alternate', str(author_b): 'Primary_Name'}
    await cc_repos['entry'].upsert(_entry(msg_id_a, reactor_a if command == 'stars_most_given' else author_a))
    await cc_repos['reaction'].upsert_active(
        ReactionDocument(
            message_id=msg_id_a,
            user_id=author_a,
            guild_id=test_guild,
            author_id=reactor_a,
            emoji_str='⭐',
            is_super=False,
            point_value=1,
            reacted_at=1704067200,
            removed=False,
            source_message_id=msg_id_a,
            source_channel_id=msg_channel,
        )
    )
    ctx = mock_ctx_factory(guild_id=test_guild)
    await getattr(stars, command)(ctx)
    description = ctx._responses[0]['kwargs']['embed'].description
    assert r'Primary\_Name' in description
    assert 'Alternate' not in description


@pytest.mark.parametrize('linked', [False, True])
async def test_shared_bot_leaderboards_retroactive_and_reversible(cc_repos, mock_ctx_factory, linked):
    from nova_core.commands.stars import stars_most_stars

    cfg = cc_repos['cfg'].ccboard
    repo = cc_repos['entry']
    bot_id = 974297735559806986
    previous = 456226577798135808
    cfg.display_names = {str(bot_id): 'poof_'}
    if linked:
        cfg.account_links = {str(previous): str(bot_id)}
    reply = _entry(msg_id_a, bot_id, net_points=10)
    reply.snapshot.author.bot = True
    reply.effective_author_id = author_a
    standalone = _entry(msg_id_b, bot_id, net_points=4, starboard_message_id=board_post_a + 1)
    standalone.snapshot.author.bot = True
    unposted = _entry(msg_id_c, bot_id, net_points=-2, starboard_message_id=None)
    unposted.snapshot.author.bot = True
    unposted.effective_author_id = author_a
    for entry in (reply, standalone, unposted):
        await repo.upsert(entry)
    if linked:
        await repo.upsert(_entry(msg_id_c + 1, previous, net_points=3, starboard_message_id=board_post_a + 2))
    original = await repo.leaderboard_most_stars(test_guild, cfg=cfg)
    streaks = await repo.recent_authors(test_guild, limit=10)
    cfg.shared_credit_bots = [str(bot_id)]
    assert await repo.leaderboard_most_stars(test_guild, cfg=cfg) == [
        {'_id': bot_id, 'total_stars': 15 if linked else 12},
        {'_id': author_a, 'total_stars': 8},
    ]
    assert await repo.leaderboard_most_starred(test_guild, cfg=cfg) == [
        {'_id': bot_id, 'starred_messages': 3 if linked else 2},
        {'_id': author_a, 'starred_messages': 1},
    ]
    ctx = mock_ctx_factory(guild_id=test_guild)
    await stars_most_stars(ctx)
    assert r'poof\_' in ctx._responses[0]['kwargs']['embed'].description
    assert await repo.recent_authors(test_guild, limit=10) == streaks
    assert await repo.get(msg_id_a) == reply
    cfg.shared_credit_bots = []
    assert await repo.leaderboard_most_stars(test_guild, cfg=cfg) == original


async def test_display_inventory_round_trip(cc_repos, mock_ctx_factory):
    """fake the interaction only, then use real redirects, stored sources and manager eligibility."""
    from nova_core.ccboard.manager import _qualifies
    from nova_core.ccboard.sources import source_channels
    from nova_core.ccboard.watcher import _resolve_redirect
    from nova_core.commands.stars import stars_random

    entries, reactions = cc_repos['entry'], cc_repos['reaction']
    display, destination = 9999999999, msg_channel + 15
    await entries.upsert(_entry(msg_id_a))
    await stars_random(mock_ctx_factory(guild_id=test_guild, channel_id=destination))
    locations = {msg_id_a: msg_channel, board_post_a: ccboard_channel, display: destination}
    for index, source in enumerate([msg_id_a] * 5 + [board_post_a] * 3 + [display] * 2):
        await reactions.upsert_active(
            ReactionDocument(
                message_id=msg_id_a,
                guild_id=test_guild,
                user_id=reactor_a + index,
                author_id=author_a,
                emoji_str='⭐',
                point_value=1,
                reacted_at=1704067200,
                source_message_id=source,
                source_channel_id=locations[source],
            )
        )
    entry = await entries.get(msg_id_a)
    votes = await reactions.list_for_message(msg_id_a)
    for source, channel in locations.items():
        assert await _resolve_redirect(test_guild, channel, source, ccboard_channel) == (msg_id_a, msg_channel)
    assert source_channels(entry, ccboard_channel, votes) == locations
    cfg = cc_repos['cfg'].ccboard
    net, positive = await reactions.linked_points(entry, cfg)
    assert (net, positive) == (10, 10)
    assert _qualifies(cfg, entry.model_copy(update={'net_points': net, 'positive_points': positive}))
    assert await entries.get(msg_id_a) == entry
    assert {v.user_id: v for v in await reactions.list_for_message(msg_id_a)} == {v.user_id: v for v in votes}


async def test_legacy_display_recovery_cap(cc_repos, component_db):
    from nova_core.ccboard.sources import source_channels

    entries = cc_repos['entry']
    old = _entry(msg_id_a).model_dump(exclude={'display_locations'})
    old['display_message_ids'] = [101, 102]
    await component_db[entries.COLLECTION].insert_one(old)
    await entries.append_display_message_id(msg_id_a, 103, channel_id=203)
    mixed = await entries.get(msg_id_a)
    vote = ReactionDocument(message_id=msg_id_a, guild_id=test_guild, user_id=reactor_a, author_id=author_a, emoji_str='⭐', reacted_at=1704067200, source_message_id=101, source_channel_id=201)
    assert source_channels(mixed, ccboard_channel, [vote]) == {msg_id_a: msg_channel, board_post_a: ccboard_channel, 101: 201, 102: None, 103: 203}
    for display in range(104, 124):
        await entries.append_display_message_id(msg_id_a, display, channel_id=display + 100)
    updated = await entries.get(msg_id_a)
    assert updated.display_message_ids == list(range(104, 124))
    assert [(item.message_id, item.channel_id) for item in updated.display_locations] == [(i, i + 100) for i in range(104, 124)]
    assert await entries.get_by_display_message(103) is None
    assert source_channels(updated, ccboard_channel, [vote])[101] == 201


@pytest_asyncio.fixture
async def tracked_sources(cc_repos, component_db, public_channels, monkeypatch):
    """replace Discord transport while retaining real intake, score headers, source reads and ownership queries."""
    import discord

    from attu_models.repositories import MessageRepository
    from nova_core.ccboard import inventory
    from nova_core.client import messages

    entries = cc_repos['entry']
    await entries.upsert(_entry(msg_id_a))
    await entries.append_display_message_id(msg_id_a, msg_id_b, channel_id=msg_channel + 1)
    channels = {key: public_channels(key) for key in (msg_channel, ccboard_channel, msg_channel + 1)}
    client = MagicMock(user=MagicMock(id=991), get_channel=channels.get)
    monkeypatch.setattr(inventory, 'bot', client)
    monkeypatch.setattr(messages, 'bot', client)
    monkeypatch.setattr(messages, '_message_repo', MessageRepository(component_db))
    original = f'https://discord.com/channels/{test_guild}/{msg_channel}/{msg_id_a}'
    header = f'**10 stars** | {original}'
    caller = MagicMock(guild=channels[msg_channel].guild, id=992)
    physical = {}

    def message(source):
        return physical[source]

    for source, channel_id, count, offset in [(msg_id_a, msg_channel, 5, 0), (board_post_a, ccboard_channel, 3, 5), (msg_id_b, msg_channel + 1, 2, 8)]:
        channel = channels[channel_id]
        channel.fetch_message = AsyncMock(side_effect=message)
        author = author_a if source == msg_id_a else client.user.id
        msg = MagicMock(id=source, guild=channel.guild, channel=channel, author=MagicMock(id=author), reference=None, snapshots=[])
        msg.content = 'original' if source == msg_id_a else header
        if source == msg_id_b:
            msg.content = ''
            msg.components = [discord.components.TextDisplay({'type': 10, 'content': header})]
        reaction = MagicMock(emoji='⭐', count_details=MagicMock(normal=count, burst=0))
        users = [MagicMock(id=reactor_a + index, bot=False) for index in range(offset, offset + count)]
        reaction.users.return_value.__aiter__.return_value = users
        msg.reactions = [reaction]
        physical[source] = msg
        for user in users:
            await cc_repos['reaction'].upsert_active(ReactionDocument(message_id=msg_id_a, author_id=author_a, user_id=user.id, guild_id=test_guild, emoji_str='⭐', reacted_at=1704067200, point_value=1, source_message_id=source, source_channel_id=channel_id))
    return caller, original, physical


async def test_inventory_resolves_all_links_and_projects_real_votes(cc_repos, tracked_sources):
    from nova_core.ccboard.blame import vote_line
    from nova_core.ccboard.inventory import inspect_sources, resolve_target
    from nova_core.ccboard.manager import _qualifies

    caller, _, physical = tracked_sources
    original = await cc_repos['entry'].get(msg_id_a)
    before = await cc_repos['reaction'].list_for_message(msg_id_a)
    for message in physical.values():
        target = await resolve_target(caller, f'https://discord.com/channels/{test_guild}/{message.channel.id}/{message.id}')
        assert target.entry == original
        result = await inspect_sources(target, caller)
        assert not result.partial
        assert {key: len(rows) for key, rows in result.rows.items()} == {msg_id_a: 5, board_post_a: 3, msg_id_b: 2}
        weights = {row.user_id: target.settings.reaction_points(row.emoji_str, is_super=row.is_super) for rows in result.rows.values() for row in rows}
        net, positive = target.settings.vote_totals(weights, author_a)
        assert (net, positive) == (10, 10)
        assert _qualifies(target.settings, original.model_copy(update={'net_points': net, 'positive_points': positive}))
        for source, rows in result.rows.items():
            vote = target.votes[rows[0].user_id]
            assert vote.source_message_id == source
            assert vote.source_channel_id == target.channels[source]
            label = {msg_id_a: 'original', board_post_a: 'board post', msg_id_b: 'display'}[source]
            assert vote_line(vote, board_post_a) == f'⭐ +1 · [{label}](<https://discord.com/channels/{test_guild}/{vote.source_channel_id}/{source}>) · <@{vote.user_id}> · tracked at <t:1704067200:f>'
    assert await cc_repos['entry'].get(msg_id_a) == original
    assert await cc_repos['reaction'].list_for_message(msg_id_a) == before


async def test_inventory_rejects_cycles_ambiguous_and_unowned_links(cc_repos, tracked_sources):
    from nova_core.ccboard.inventory import SourceError, resolve_target

    caller, link, physical = tracked_sources
    entries = cc_repos['entry']
    with pytest.raises(SourceError):
        await resolve_target(caller, link.replace(str(msg_channel), str(ccboard_channel)))
    with pytest.raises(SourceError):
        await resolve_target(caller, link.replace(str(test_guild), '234'))
    display = physical[msg_id_b]
    display.id = msg_id_c
    physical[msg_id_c] = display
    with pytest.raises(SourceError):
        await resolve_target(caller, f'https://discord.com/channels/{test_guild}/{msg_channel + 1}/{msg_id_c}')
    await entries.upsert(_entry(msg_id_c, starboard_message_id=msg_id_b))
    with pytest.raises(SourceError):
        await resolve_target(caller, link)
    await entries.upsert(_entry(msg_id_c, starboard_message_id=None))
    await entries.set_starboard_message(msg_id_a, msg_id_a)
    with pytest.raises(SourceError):
        await resolve_target(caller, link)


async def test_inventory_partial_and_forbidden_sources(tracked_sources):
    import discord

    from nova_core.ccboard.inventory import SourceError, inspect_sources, resolve_target

    caller, link, physical = tracked_sources
    board = physical[board_post_a]
    board.content = board.content.replace(str(msg_id_a), str(msg_id_c))
    display = physical[msg_id_b]
    display.channel.permissions_for.side_effect = lambda who: discord.Permissions(view_channel=who is not display.guild.me, read_message_history=True)
    result = await inspect_sources(await resolve_target(caller, link), caller)
    assert result.incomplete == {board_post_a, msg_id_b}
    assert set(result.rows) == {msg_id_a}
    display.channel.fetch_message.assert_not_awaited()
    with pytest.raises(SourceError):
        await resolve_target(caller, f'https://discord.com/channels/{test_guild}/{msg_channel + 1}/{msg_id_b}')


async def test_inventory_discards_concurrent_vote(cc_repos, tracked_sources):
    from nova_core import ccboard
    from nova_core.ccboard.inventory import SourceError, inspect_sources, resolve_target

    caller, link, physical = tracked_sources
    target = await resolve_target(caller, link)

    async def during_read(mid):
        assert not ccboard.get_lock(msg_id_a).locked()
        await cc_repos['reaction'].soft_delete(msg_id_a, reactor_a, expected_emoji='⭐', now=1704067201)
        return physical[mid]

    physical[board_post_a].channel.fetch_message.side_effect = during_read
    with pytest.raises(SourceError):
        await inspect_sources(target, caller)


async def test_inventory_recovers_legacy_display_channels(cc_repos, tracked_sources):
    from nova_core.ccboard.inventory import inspect_sources, resolve_target
    from nova_core.client.messages import _get_repo

    caller, link, physical = tracked_sources
    entry = _entry(msg_id_a)
    entry.display_message_ids = [msg_id_c]
    await cc_repos['entry'].upsert(entry)
    channel = physical[msg_id_b].channel
    copy = MagicMock(id=msg_id_c, channel=channel, guild=channel.guild, author=physical[msg_id_b].author, content=physical[board_post_a].content, reactions=[], snapshots=[], reference=None)
    physical[msg_id_c] = copy
    target = await resolve_target(caller, link)
    assert target.channels[msg_id_c] is None
    result = await inspect_sources(target, caller)
    assert result.incomplete == {msg_id_c}
    assert len(result.rows[msg_id_b]) == 2
    direct = await resolve_target(caller, f'https://discord.com/channels/{test_guild}/{channel.id}/{msg_id_c}')
    assert direct.channels[msg_id_c] == channel.id
    saved = _snapshot(msg_id_c)
    saved.channel_id = channel.id
    await _get_repo().upsert(saved)
    recovered = await inspect_sources(await resolve_target(caller, link), caller)
    assert not recovered.partial
    assert recovered.rows[msg_id_c] == []
    assert await cc_repos['entry'].get(msg_id_a) == entry


async def test_inventory_bounds_slow_display_reads(cc_repos, tracked_sources, monkeypatch):
    import asyncio

    from nova_core.ccboard import inventory
    from nova_core.ccboard.documents import DisplayLocation

    caller, link, physical = tracked_sources
    channel = physical[msg_id_b].channel
    entry = _entry(msg_id_a)
    entry.display_message_ids = list(range(msg_id_b, msg_id_b + 20))
    entry.display_locations = [DisplayLocation(message_id=mid, channel_id=channel.id) for mid in entry.display_message_ids]
    await cc_repos['entry'].upsert(entry)
    target = await inventory.resolve_target(caller, link)

    async def stalled(mid):
        await asyncio.Event().wait()

    channel.fetch_message.side_effect = stalled
    monkeypatch.setattr(inventory, '_SCAN_SECONDS', 0.05)
    monkeypatch.setattr(inventory, '_SOURCE_SECONDS', 0.02)
    result = await inventory.inspect_sources(target, caller)
    assert result.incomplete == set(entry.display_message_ids)
    assert 1 <= channel.fetch_message.await_count < 20
    assert len(result.rows[msg_id_a]) == 5


async def test_inventory_rechecks_ownership_after_read(cc_repos, tracked_sources):
    from nova_core.ccboard.inventory import SourceError, inspect_sources, resolve_target

    caller, link, physical = tracked_sources
    target = await resolve_target(caller, link)

    async def relink(mid):
        await cc_repos['entry'].set_starboard_message(msg_id_a, None)
        return physical[mid]

    physical[board_post_a].channel.fetch_message.side_effect = relink
    with pytest.raises(SourceError):
        await inspect_sources(target, caller)


@pytest.mark.parametrize('unavailable', [False, True])
async def test_find_only_removes_confirmed_missing_board_vote(cc_repos, tracked_sources, unavailable):
    from nova_core.ccboard.reconcile import reconcile_link

    caller, link, physical = tracked_sources
    board = physical[board_post_a]
    board.reactions[0].users.return_value.__aiter__.return_value = [MagicMock(id=reactor_a + index, bot=False) for index in (5, 6)]
    if unavailable:
        board.channel.fetch_message.side_effect = TimeoutError
    result = await reconcile_link(caller, link, dry_run=False, refresh=True)
    assert result.details['partial'] is unavailable
    assert result.details['net'] == (10 if unavailable else 9)
    assert result.details['remove'] == (0 if unavailable else 1)
    assert ('link' in result.details) is not unavailable
    votes = await cc_repos['reaction'].list_for_message(msg_id_a, include_removed=False)
    assert len(votes) == result.details['net']
    assert all(row.reacted_at == 1704067200 for row in votes)


async def test_recover_untracked_original_once(cc_repos, tracked_sources):
    from nova_core.ccboard.reconcile import reconcile_link
    from nova_core.client.messages import _get_repo

    caller, _, physical = tracked_sources
    original = physical[msg_id_a]
    original.id = msg_id_c
    physical[msg_id_c] = original
    link = f'https://discord.com/channels/{test_guild}/{msg_channel}/{msg_id_c}'
    await _get_repo().upsert(_snapshot(msg_id_c))
    reactions = original.reactions
    original.reactions = []
    empty = await reconcile_link(caller, link, dry_run=False, refresh=True)
    assert empty.user_error
    assert await cc_repos['entry'].get(msg_id_c) is None
    original.reactions = reactions
    result = await reconcile_link(caller, link, dry_run=False, refresh=True)
    assert result.details['status'] == 'post creation queued'
    assert result.details['add'] == 5
    assert (await cc_repos['entry'].get(msg_id_c)).is_dirty
    repeat = await reconcile_link(caller, link, dry_run=False, refresh=True)
    assert repeat.details['match'] == 5
    assert repeat.details['add'] == 0


async def test_guild_reconcile_matches_all_sources_without_forcing_refresh(cc_repos, tracked_sources, monkeypatch):
    from nova_core.ccboard import auditor

    caller, _, _ = tracked_sources
    monkeypatch.setattr(auditor, '_get_bot', lambda: MagicMock(get_guild=lambda _: MagicMock(me=caller)))
    await cc_repos['entry'].set_points(msg_id_a, net_points=10, positive_points=10)
    result = await auditor.auditor_task.reconcile_entry(test_guild, msg_id_a, dry_run=True)
    assert result.details['match'] == 10
    assert not result.mutated
    result = await auditor.auditor_task.reconcile_guild(test_guild, dry_run=False)
    assert result.details['mutated'] == 0
    assert not (await cc_repos['entry'].get(msg_id_a)).is_dirty


async def test_find_coalesces_and_retries_refresh(cc_repos, tracked_sources, monkeypatch):
    from freezegun import freeze_time

    from nova_core.ccboard import manager
    from nova_core.ccboard.reconcile import reconcile_link
    from nova_core.client.core import bot

    caller, link, physical = tracked_sources
    entries = cc_repos['entry']
    await entries.mark_dirty(msg_id_a, last_reaction_at=1704067200)
    for _ in range(2):
        await reconcile_link(caller, link, dry_run=False, refresh=True)
    channel = physical[board_post_a].channel
    monkeypatch.setattr(bot, 'get_channel', lambda cid: physical[msg_id_a].channel if cid == msg_channel else channel)
    edit = AsyncMock(side_effect=[TimeoutError, None])
    monkeypatch.setattr(manager, 'edit_post', edit)
    task = manager.ManagerTask()
    cfg = cc_repos['cfg'].ccboard
    with freeze_time('2024-01-01 00:00:59'):
        await task._drain(test_guild, cfg, posted=True)
        edit.assert_not_awaited()
    with freeze_time('2024-01-01 00:01:00'):
        await task._drain(test_guild, cfg, posted=True)
        assert (await entries.get(msg_id_a)).is_dirty
        await task._drain(test_guild, cfg, posted=True)
        await task._drain(test_guild, cfg, posted=True)
        assert edit.await_count == 2
        assert not (await entries.get(msg_id_a)).is_dirty
        channel.send.assert_not_called()


async def test_find_error_stays_private(cc_repos, tracked_sources, mock_ctx_factory):
    from nova_core.commands.stars import stars_find

    caller, link, physical = tracked_sources
    ctx = mock_ctx_factory(guild_id=test_guild)
    ctx.author = caller
    physical[msg_id_a].channel.fetch_message.side_effect = OSError('private transport detail')
    await stars_find(ctx, link)
    ctx.defer.assert_awaited_once_with(ephemeral=True)
    ctx.respond.assert_not_awaited()
    ctx.interaction.delete_original_response.assert_not_awaited()
    sent = ctx.interaction.edit_original_response.await_args.kwargs
    assert sent['content'] == f"<https://discord.com/channels/{test_guild}/{ccboard_channel}/{board_post_a}>\nI couldn't fetch that message from Discord"
    assert sent['allowed_mentions'].to_dict()['parse'] == []
    assert not (await cc_repos['entry'].get(msg_id_a)).is_dirty


async def test_find_keeps_verified_link_when_original_missing(cc_repos, tracked_sources):
    from nova_core.ccboard.reconcile import reconcile_link

    caller, link, physical = tracked_sources
    physical[msg_id_a].channel.fetch_message.side_effect = TimeoutError
    result = await reconcile_link(caller, link, dry_run=False, refresh=True)
    assert result.user_error
    assert result.details['link'].endswith(f'/{ccboard_channel}/{board_post_a}')
    assert not (await cc_repos['entry'].get(msg_id_a)).is_dirty


async def test_find_handles_deleted_board_and_partial_display(cc_repos, tracked_sources):
    import discord

    from nova_core.ccboard.reconcile import reconcile_link

    caller, link, physical = tracked_sources
    physical[board_post_a].channel.fetch_message.side_effect = discord.NotFound(MagicMock(status=404), {'code': 10008, 'message': 'Unknown Message'})
    result = await reconcile_link(caller, link, dry_run=False, refresh=True)
    assert 'link' not in result.details
    assert result.details['status'] == 'board post missing, recovery queued'
    assert result.details['net'] == 10
    assert (await cc_repos['entry'].get(msg_id_a)).is_dirty


async def test_find_guards_legacy_totals_and_partial_sources(cc_repos, tracked_sources, component_db):
    from nova_core.ccboard.reconcile import reconcile_link

    caller, link, physical = tracked_sources
    physical[msg_id_b].channel.fetch_message.side_effect = TimeoutError
    partial = await reconcile_link(caller, link, dry_run=False, refresh=True)
    assert partial.details['link'].endswith(str(board_post_a))
    assert partial.details['partial']
    assert partial.details['net'] == 10
    await component_db[cc_repos['reaction'].COLLECTION].delete_many({'message_id': msg_id_a})
    unknown = await reconcile_link(caller, link, dry_run=False, refresh=True)
    assert unknown.user_error
    assert not unknown.mutated
    assert (await cc_repos['entry'].get(msg_id_a)).net_points == 10


async def test_rerun_repairs_interrupted_totals_without_duplicate_votes(cc_repos, tracked_sources, monkeypatch):
    from nova_core.ccboard.reconcile import reconcile_link

    caller, link, physical = tracked_sources
    board = physical[board_post_a]
    board.reactions = []
    entries = cc_repos['entry']
    with monkeypatch.context() as fault:
        fault.setattr(entries, 'set_points', AsyncMock(side_effect=TimeoutError))
        with pytest.raises(TimeoutError):
            await reconcile_link(caller, link, dry_run=False)
    result = await reconcile_link(caller, link, dry_run=False)
    assert result.mutated
    assert 'APPLIED' in result.summary
    assert result.details['match'] == 7
    assert result.details['remove'] == 0
    assert (await entries.get(msg_id_a)).net_points == 7


@pytest.mark.parametrize(('weight', 'threshold', 'negative', 'queued'), [(1, 11, None, False), (-1, 3, -10, True), (-1, 3, -11, False)])
async def test_find_applies_both_thresholds(cc_repos, tracked_sources, weight, threshold, negative, queued):
    from nova_core.ccboard.reconcile import reconcile_link

    caller, link, _ = tracked_sources
    cfg = cc_repos['cfg'].ccboard
    cfg.emojis = {'⭐': weight}
    cfg.weights_updated_at = 1704067201
    cfg.threshold = threshold
    cfg.negative_threshold = negative
    await cc_repos['entry'].set_starboard_message(msg_id_a, None)
    result = await reconcile_link(caller, link, dry_run=False, refresh=True)
    assert result.details['net'] == weight * 10
    assert (await cc_repos['entry'].get(msg_id_a)).is_dirty is queued


@pytest.mark.parametrize('hidden', [True, False])
async def test_blame_after_find_is_public_and_read_only(cc_repos, tracked_sources, mock_ctx_factory, hidden):
    import discord

    from nova_core.commands.stars import stars_blame, stars_find

    caller, link, physical = tracked_sources
    ctx = mock_ctx_factory(guild_id=test_guild)
    ctx.author = caller
    await stars_find(ctx, link)
    before = await cc_repos['entry'].get(msg_id_a)
    votes = await cc_repos['reaction'].list_for_message(msg_id_a)
    if hidden:
        physical[msg_id_b].channel.permissions_for.side_effect = lambda who: discord.Permissions(view_channel=who != caller, read_message_history=True)
    for msg in physical.values():
        msg.reactions[0].users.reset_mock()
    ctx = mock_ctx_factory(guild_id=test_guild)
    ctx.author = caller
    ctx.interaction.edit_original_response = AsyncMock()
    await stars_blame(ctx, link)
    ctx.defer.assert_awaited_once_with(ephemeral=True)
    sent = ctx.interaction.edit_original_response.await_args.kwargs
    assert sent['allowed_mentions'].to_dict()['parse'] == []
    assert ctx.respond.await_args.kwargs['ephemeral'] is False
    assert ctx.respond.await_args.kwargs['allowed_mentions'].to_dict()['parse'] == []
    ctx.interaction.delete_original_response.assert_awaited_once()
    heading, *rows = ctx.respond.await_args.args[0].splitlines()
    assert '10 points' in heading
    assert len(rows) == 10
    for i, row in enumerate(rows):
        msg = physical[msg_id_a if i < 5 else board_post_a if i < 8 else msg_id_b]
        label = {msg_id_a: 'original', board_post_a: 'board post', msg_id_b: 'display'}[msg.id]
        assert row == f'⭐ +1 · [{label}](<https://discord.com/channels/{test_guild}/{msg.channel.id}/{msg.id}>) · <@{reactor_a + i}> · tracked at <t:1704067200:f>'
    for msg in physical.values():
        msg.reactions[0].users.assert_not_called()
    assert before.is_dirty
    assert await cc_repos['entry'].get(msg_id_a) == before
    assert await cc_repos['reaction'].list_for_message(msg_id_a) == votes


async def test_blame_unknown_and_disabled(cc_repos, tracked_sources, mock_ctx_factory):
    from nova_core.commands.stars import stars_blame

    caller, link, physical = tracked_sources
    ctx = mock_ctx_factory(guild_id=test_guild)
    ctx.author = caller
    physical[msg_id_c] = physical[msg_id_a]
    physical[msg_id_c].id = msg_id_c
    await stars_blame(ctx, f'https://discord.com/channels/{test_guild}/{msg_channel}/{msg_id_c}')
    assert "isn't tracking" in ctx._responses[-1]['args'][0]
    assert await cc_repos['entry'].get(msg_id_c) is None
    cc_repos['cfg'].ccboard.enabled = False
    await stars_blame(ctx, link)
    assert 'unavailable here' in ctx._responses[-1]['args'][0]


async def test_find_recovers_six_live_stars_after_purge(cc_repos, tracked_sources, mock_ctx_factory, monkeypatch):
    """purge removes the entry but leaves removed reaction rows and live Discord stars."""
    import discord

    from nova_core.ccboard import inventory
    from nova_core.client import intake
    from nova_core.client.messages import _get_repo
    from nova_core.commands.stars import stars_blame, stars_find

    caller, link, physical = tracked_sources
    channel = physical[msg_id_a].channel
    channel.permissions_for.side_effect = lambda who: discord.Permissions(view_channel=who is channel.guild.me, read_message_history=True)
    monkeypatch.setattr(intake.bot, 'get_channel', inventory.bot.get_channel)
    doc = _snapshot(msg_id_a)
    doc.public = False
    await _get_repo().upsert(doc)
    await cc_repos['entry'].delete(msg_id_a)
    ctx = mock_ctx_factory(guild_id=test_guild)
    ctx.author = caller
    await stars_blame(ctx, link)
    assert "isn't tracking" in ctx._responses[-1]['args'][0]
    reaction = physical[msg_id_a].reactions[0]
    reaction.count_details.normal = 6
    reaction.users.return_value.__aiter__.return_value = [MagicMock(id=reactor_a + index, bot=False) for index in range(6)]

    # active orphan votes still block an unsafe overwrite
    await stars_find(ctx, link)
    assert await cc_repos['entry'].get(msg_id_a) is None
    await cc_repos['reaction'].soft_delete_all_for_message(msg_id_a, now=1704067210)
    await stars_find(ctx, link)
    entry = await cc_repos['entry'].get(msg_id_a)
    assert entry is not None
    assert entry.net_points == 6
    assert entry.is_dirty
    assert 'post creation queued' in ctx._responses[-1]['args'][0]
    rows = await cc_repos['reaction'].list_for_message(msg_id_a, include_removed=False)
    assert len(rows) == 6
    assert all(row.source_message_id == msg_id_a for row in rows)


class TestFindInput:
    async def test_find_rejects_invalid_link(self, mock_ctx_factory):
        """find responds ephemeral when given a non-discord message link"""
        ctx = mock_ctx_factory(guild_id=test_guild)

        from nova_core.commands.stars import stars_find

        await stars_find(ctx, message_link='not-a-link')

        assert ctx._responses[0]['kwargs'].get('ephemeral') is True
        assert 'does not look like a discord message link' in ctx._responses[0]['args'][0]

    async def test_find_rejects_wrong_guild_link(self, mock_ctx_factory):
        """find responds ephemeral when the message link is from a different guild"""
        ctx = mock_ctx_factory(guild_id=test_guild)
        other_guild = 9999999999
        message_link = f'https://discord.com/channels/{other_guild}/{msg_channel}/8002'

        from nova_core.commands.stars import stars_find

        await stars_find(ctx, message_link=message_link)

        assert ctx._responses[0]['kwargs'].get('ephemeral') is True
        assert 'different server' in ctx._responses[0]['args'][0]


@pytest.mark.parametrize('periodic', [False, True])
async def test_backfill_discovers_six_stars_then_reconciles_removal(cc_repos, tracked_sources, monkeypatch, periodic):
    """history transport is stubbed, leaving CCBoard intake, discovery, locking and writes real."""
    from nova_core.client.messages import _get_repo
    from nova_core.tasks import message_backfill as tasks

    caller, _, physical = tracked_sources
    original = physical[msg_id_a]
    channel = original.channel
    original.guild.me = caller
    await cc_repos['entry'].delete(msg_id_a)
    await cc_repos['reaction'].soft_delete_all_for_message(msg_id_a, now=1704067210)
    reaction = original.reactions[0]
    reaction.count_details.normal = 6
    reaction.users.return_value.__aiter__.return_value = [MagicMock(id=reactor_a + i, bot=False) for i in range(6)]
    doc = _snapshot(msg_id_a)
    doc.public = False
    if periodic:
        await _get_repo().upsert(doc)
        monkeypatch.setattr(tasks, 'bot', MagicMock(get_channel=lambda _: channel, get_guild=lambda _: original.guild))
        monkeypatch.setattr(tasks.message_backfill_task, '_collect_channels', AsyncMock(return_value=[channel]))
        channel.history.return_value.__aiter__.return_value = [original]
        task = tasks.BoardScanTask()
        run = task.run
    else:
        monkeypatch.setattr(tasks, 'build_message_doc', AsyncMock(return_value=doc))

        async def run():
            assert await tasks.message_backfill_task._reconcile_message(test_guild, original)

    await run()
    entry = await cc_repos['entry'].get(msg_id_a)
    assert entry.net_points == 6
    assert entry.is_dirty
    await run()
    assert await cc_repos['entry'].get(msg_id_a) == entry
    original.reactions = []
    await run()
    assert (await cc_repos['entry'].get(msg_id_a)).net_points == 0
    assert not await cc_repos['reaction'].list_for_message(msg_id_a, include_removed=False)
