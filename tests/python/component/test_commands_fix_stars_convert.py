# SPDX-License-Identifier: Apache-2.0
"""tests.python.component.test_commands_fix_stars_convert | starboard -> ccboard migration."""

import time

import pytest
import pytest_asyncio

from nova_core.ccboard.repositories import EntryRepository, ReactionRepository
from nova_core.config import GuildCCBoard
from nova_core.database.models import (
    MessageAuthor,
    MessageContent,
    MessageDocument,
    MessageRefs,
    StarredMessageDocument,
)
from nova_core.database.repositories import MessageRepository
from nova_core.starboard.repositories import StarboardRepository


pytestmark = pytest.mark.component

test_guild = 1234567890
sb_channel = 4000000010
msg_channel = 4000000011
author_a = 100000010
author_bot = 100000099
user_1 = 200000010
user_2 = 200000020
user_3 = 200000030
reply_target_user = 200000040

msg_id = 8881000001
msg_id_bot_reply = 8881000002
reply_target_msg_id = 8881000099
sb_post_id = 8882000001


def _now() -> int:
    return int(time.time())


def _starred(message_id: int, *, author_id: int = author_a, reactions: dict | None = None, super_reactions: dict | None = None, starboard_message_id: int | None = sb_post_id) -> StarredMessageDocument:
    return StarredMessageDocument(
        message_id=message_id,
        channel_id=msg_channel,
        guild_id=test_guild,
        author_id=author_id,
        reactions=reactions if reactions is not None else {'⭐': [user_1]},
        super_reactions=super_reactions if super_reactions is not None else {},
        total_reactions=sum(len(v) for v in (reactions or {'⭐': [user_1]}).values()),
        starboard_message_id=starboard_message_id,
    )


def _message(message_id: int, *, author_id: int = author_a, bot: bool = False, reply_to: int | None = None) -> MessageDocument:
    return MessageDocument(
        message_id=message_id,
        guild_id=test_guild,
        channel_id=msg_channel,
        author=MessageAuthor(id=author_id, name=f'user-{author_id}', bot=bot),
        content=MessageContent(text='hello world'),
        refs=MessageRefs(reply_to=reply_to),
        created_at=_now() - 3600,
    )


@pytest_asyncio.fixture
async def convert_repos(component_db, make_guild, public_channels):
    """wire real repositories into module singletons and configure ccboard emoji weights"""
    sb_repo = StarboardRepository(component_db)
    msg_repo = MessageRepository(component_db)
    reaction_repo = ReactionRepository(component_db)
    entry_repo = EntryRepository(component_db)

    await sb_repo.init_indexes()
    await msg_repo.init_indexes()
    await reaction_repo.init_indexes()
    await entry_repo.init_indexes()

    cfg = make_guild(guild_id=test_guild)
    cfg.starboard.channel_id = sb_channel
    cfg.starboard.emojis = {'⭐': '#EEDD20'}
    cfg.ccboard = GuildCCBoard(
        enabled=True,
        channel_id=sb_channel,
        emojis={'⭐': 1, '💀': -1},
        super_bonus=2,
        threshold=2,
    )

    import nova_core.ccboard as _ccboard
    import nova_core.client.messages as _messages
    import nova_core.starboard.handlers as _starboard

    _starboard._starboard_repo = sb_repo
    _messages._message_repo = msg_repo
    _ccboard._reaction_repo = reaction_repo
    _ccboard._entry_repo = entry_repo

    yield {'sb': sb_repo, 'msg': msg_repo, 'reaction': reaction_repo, 'entry': entry_repo, 'cfg': cfg}

    _starboard._starboard_repo = None
    _messages._message_repo = None
    _ccboard._reaction_repo = None
    _ccboard._entry_repo = None


class TestConvertMigration:
    async def test_creates_entry_and_reactions(self, convert_repos):
        """one starred message with three regular star reactions migrates to one entry and three reaction docs"""
        from nova_core.ccboard.migration import job_convert_starboard_to_ccboard

        await convert_repos['sb'].upsert(_starred(msg_id, reactions={'⭐': [user_1, user_2, user_3]}))
        await convert_repos['msg'].upsert(_message(msg_id))

        stats = await job_convert_starboard_to_ccboard(test_guild)

        assert stats['entries_processed'] == 1
        assert stats['reactions_migrated'] == 3
        assert stats['placeholder'] == 0

        entry = await convert_repos['entry'].get(msg_id)
        assert entry is not None
        assert entry.author_id == author_a
        assert entry.starboard_message_id == sb_post_id
        assert entry.snapshot.message_id == msg_id
        assert entry.net_points == 3
        assert entry.positive_points == 3
        assert entry.is_dirty is False

        reactions = await convert_repos['reaction'].list_for_message(msg_id, include_removed=False)
        assert len(reactions) == 3
        assert {r.user_id for r in reactions} == {user_1, user_2, user_3}
        assert all(r.point_value == 1 for r in reactions)
        assert all(r.is_super is False for r in reactions)
        assert all(r.source_message_id == msg_id for r in reactions)

    async def test_super_reaction_carries_bonus_and_overrides_regular(self, convert_repos):
        """user in both reactions and super_reactions for same emoji gets the super (higher-value) record"""
        from nova_core.ccboard.migration import job_convert_starboard_to_ccboard

        starred = _starred(
            msg_id,
            reactions={'⭐': [user_1, user_2]},
            super_reactions={'⭐': [user_1]},
        )
        starred.total_reactions = 2  # legacy raw count of distinct user-reactions
        await convert_repos['sb'].upsert(starred)
        await convert_repos['msg'].upsert(_message(msg_id))

        await job_convert_starboard_to_ccboard(test_guild)

        reactions = {r.user_id: r for r in await convert_repos['reaction'].list_for_message(msg_id, include_removed=False)}
        assert len(reactions) == 2
        assert reactions[user_1].is_super is True
        assert reactions[user_1].point_value == 1 + 2  # weight + super_bonus
        assert reactions[user_2].is_super is False
        assert reactions[user_2].point_value == 1

        entry = await convert_repos['entry'].get(msg_id)
        assert entry is not None
        assert entry.net_points == 1 + (1 + 2)
        assert entry.positive_points == 1 + (1 + 2)

    async def test_negative_emoji_reduces_net_but_not_positive(self, convert_repos):
        """💀 has weight -1; net drops, positive stays at the ⭐ count"""
        from nova_core.ccboard.migration import job_convert_starboard_to_ccboard

        await convert_repos['sb'].upsert(_starred(msg_id, reactions={'⭐': [user_1, user_2], '💀': [user_3]}))
        await convert_repos['msg'].upsert(_message(msg_id))

        await job_convert_starboard_to_ccboard(test_guild)

        entry = await convert_repos['entry'].get(msg_id)
        assert entry is not None
        assert entry.net_points == 1 + 1 - 1
        assert entry.positive_points == 1 + 1

    async def test_bot_reply_attribution_credits_user(self, convert_repos):
        """starred message authored by a bot that replies to a user is credited to that user via effective_author_id"""
        from nova_core.ccboard.migration import job_convert_starboard_to_ccboard

        await convert_repos['msg'].upsert(_message(reply_target_msg_id, author_id=reply_target_user))
        await convert_repos['msg'].upsert(_message(msg_id_bot_reply, author_id=author_bot, bot=True, reply_to=reply_target_msg_id))
        await convert_repos['sb'].upsert(_starred(msg_id_bot_reply, author_id=author_bot, reactions={'⭐': [user_1]}))

        await job_convert_starboard_to_ccboard(test_guild)

        entry = await convert_repos['entry'].get(msg_id_bot_reply)
        assert entry is not None
        assert entry.author_id == author_bot
        assert entry.effective_author_id == reply_target_user
        assert entry.reply_snapshot is not None
        assert entry.reply_snapshot.author.id == reply_target_user

    async def test_missing_message_uses_placeholder(self, convert_repos, public_channels):
        """a missing message in a verified channel uses a placeholder"""
        from unittest.mock import MagicMock, patch

        import discord

        from nova_core.ccboard.migration import job_convert_starboard_to_ccboard

        await convert_repos['sb'].upsert(_starred(msg_id, reactions={'⭐': [user_1]}))

        channel = public_channels(msg_channel)
        channel.fetch_message.side_effect = discord.NotFound(MagicMock(), 'not found')
        with patch('nova_core.client.core.bot.get_channel', return_value=channel):
            stats = await job_convert_starboard_to_ccboard(test_guild)

        assert stats['placeholder'] == 1
        entry = await convert_repos['entry'].get(msg_id)
        assert entry is not None
        assert entry.snapshot.created_at == 0
        assert entry.snapshot.author.id == author_a

    async def test_idempotent(self, convert_repos):
        """running the migration twice yields the same final state"""
        from nova_core.ccboard.migration import job_convert_starboard_to_ccboard

        await convert_repos['sb'].upsert(_starred(msg_id, reactions={'⭐': [user_1, user_2]}))
        await convert_repos['msg'].upsert(_message(msg_id))

        stats_1 = await job_convert_starboard_to_ccboard(test_guild)
        entry_1 = await convert_repos['entry'].get(msg_id)
        reactions_1 = await convert_repos['reaction'].list_for_message(msg_id, include_removed=False)
        assert entry_1 is not None

        stats_2 = await job_convert_starboard_to_ccboard(test_guild)
        entry_2 = await convert_repos['entry'].get(msg_id)
        reactions_2 = await convert_repos['reaction'].list_for_message(msg_id, include_removed=False)
        assert entry_2 is not None

        assert stats_2['entries_processed'] == stats_1['entries_processed']
        assert stats_2['reactions_migrated'] == stats_1['reactions_migrated']
        assert entry_2.net_points == entry_1.net_points
        assert entry_2.positive_points == entry_1.positive_points
        assert entry_2.starboard_message_id == entry_1.starboard_message_id
        # the second run should not overwrite last_synced_at with a fresh value -
        # existing entries preserve it so the manager doesn't re-pick them
        assert entry_2.last_synced_at == entry_1.last_synced_at
        assert {r.user_id for r in reactions_2} == {r.user_id for r in reactions_1}

    async def test_skips_unweighted_emojis(self, convert_repos):
        """reactions on emojis not in ccboard.emojis are skipped (counted in stats), not weighted as 0"""
        from nova_core.ccboard.migration import job_convert_starboard_to_ccboard

        await convert_repos['sb'].upsert(_starred(msg_id, reactions={'⭐': [user_1], '🦄': [user_2, user_3]}))
        await convert_repos['msg'].upsert(_message(msg_id))

        stats = await job_convert_starboard_to_ccboard(test_guild)

        assert stats['reactions_migrated'] == 1
        assert stats['skipped_unweighted_emojis'] == 2

        reactions = await convert_repos['reaction'].list_for_message(msg_id, include_removed=False)
        assert len(reactions) == 1
        assert reactions[0].user_id == user_1

    async def test_no_emojis_configured_short_circuits(self, convert_repos):
        """guild with empty ccboard.emojis returns early without writing anything"""
        from nova_core.ccboard.migration import job_convert_starboard_to_ccboard

        convert_repos['cfg'].ccboard.emojis = {}
        await convert_repos['sb'].upsert(_starred(msg_id, reactions={'⭐': [user_1]}))
        await convert_repos['msg'].upsert(_message(msg_id))

        stats = await job_convert_starboard_to_ccboard(test_guild)

        assert stats['skipped_no_config'] == 1
        assert stats['entries_processed'] == 0
        assert await convert_repos['entry'].get(msg_id) is None


async def test_preview_matches_paused_conversion(convert_repos, monkeypatch):
    from unittest.mock import AsyncMock

    from nova_core.ccboard import migration

    cfg = convert_repos['cfg']
    cfg.ccboard.enabled = False
    await convert_repos['sb'].upsert(_starred(msg_id, reactions={'⭐': [user_1, user_2], '💀': [user_2]}))
    await convert_repos['sb'].upsert(_starred(msg_id_bot_reply, super_reactions={'⭐': [user_1]}, starboard_message_id=None))
    await convert_repos['msg'].upsert(_message(msg_id))
    fetch = AsyncMock(return_value=None)
    monkeypatch.setattr(migration, '_fetch_message_from_discord', fetch)

    preview = await migration.convert_guild(test_guild)
    fetch.assert_not_awaited()
    assert not await convert_repos['entry'].has_guild_data(test_guild)
    assert not await convert_repos['reaction'].has_guild_data(test_guild)
    assert preview['missing_snapshots'] == 1
    assert preview['linked_below_threshold'] == preview['linked_posts'] == 1
    assert preview['unlinked_above_threshold'] == 1
    assert preview['collapsed_votes'] == 2
    assert preview['reactions_migrated'] == 3

    cfg.starboard.enabled = False
    result = await migration.convert_guild(test_guild, dry_run=False)
    assert result == {**preview, 'placeholder': 1}
    entry = await convert_repos['entry'].get(msg_id)
    assert entry.starboard_message_id == sb_post_id
    assert (entry.net_points, entry.positive_points, entry.is_dirty) == (0, 1, False)
    assert (await convert_repos['entry'].get(msg_id_bot_reply)).positive_points == 3
    assert (await convert_repos['sb'].get(msg_id)).starboard_message_id == sb_post_id
    assert not await convert_repos['entry'].has_guild_data(test_guild + 1)
    with pytest.raises(migration.ConversionBlockedError, match='already contains'):
        await migration.convert_guild(test_guild, dry_run=False)
    await convert_repos['entry'].delete(msg_id)
    await convert_repos['entry'].delete(msg_id_bot_reply)
    with pytest.raises(migration.ConversionBlockedError, match='already contains'):
        await migration.convert_guild(test_guild, dry_run=False)


async def test_unweighted_history_blocks_entire_copy(convert_repos):
    from nova_core.ccboard.migration import ConversionBlockedError, convert_guild

    cfg = convert_repos['cfg']
    cfg.starboard.enabled = cfg.ccboard.enabled = False
    await convert_repos['sb'].upsert(_starred(msg_id))
    await convert_repos['sb'].upsert(_starred(msg_id_bot_reply, super_reactions={'old': [user_2]}))
    assert (await convert_guild(test_guild))['skipped_unweighted_emojis'] == 1
    with pytest.raises(ConversionBlockedError, match='historical emoji'):
        await convert_guild(test_guild, dry_run=False)
    assert not await convert_repos['entry'].has_guild_data(test_guild)


async def test_interrupted_copy_requires_inspection(convert_repos, monkeypatch):
    from nova_core.ccboard.migration import ConversionBlockedError, convert_guild

    cfg = convert_repos['cfg']
    cfg.starboard.enabled = cfg.ccboard.enabled = False
    await convert_repos['sb'].upsert(_starred(msg_id))
    await convert_repos['msg'].upsert(_message(msg_id))
    original = convert_repos['reaction'].upsert_active

    async def change_settings(doc):
        await original(doc)
        cfg.ccboard.enabled = True

    monkeypatch.setattr(convert_repos['reaction'], 'upsert_active', change_settings)
    with pytest.raises(ConversionBlockedError, match='settings changed'):
        await convert_guild(test_guild, dry_run=False)
    cfg.ccboard.enabled = False
    with pytest.raises(ConversionBlockedError, match='already contains'):
        await convert_guild(test_guild, dry_run=False)
    assert (await convert_repos['sb'].get(msg_id)).starboard_message_id == sb_post_id


async def test_exclusions_preserve_history_without_importing_votes(convert_repos, monkeypatch):
    from unittest.mock import AsyncMock

    from nova_core.ccboard import migration

    cfg = convert_repos['cfg']
    cfg.ccboard.enabled = False
    cfg.starboard.enabled = False
    cfg.ccboard.migration_exclusions = {str(msg_id): str(sb_post_id), str(reply_target_msg_id): None}
    excluded = _starred(msg_id, reactions={'retired': [user_1]})
    await convert_repos['sb'].upsert(excluded)
    await convert_repos['sb'].upsert(_starred(reply_target_msg_id, starboard_message_id=None))
    await convert_repos['sb'].upsert(_starred(msg_id_bot_reply, starboard_message_id=sb_post_id + 1))
    await convert_repos['msg'].upsert(_message(msg_id_bot_reply))
    fetch = AsyncMock()
    monkeypatch.setattr(migration, '_fetch_message_from_discord', fetch)

    preview = await migration.convert_guild(test_guild)
    assert preview['excluded_entries'] == 2
    assert preview['entries_processed'] == preview['linked_posts'] == preview['reactions_migrated'] == 1
    assert preview['missing_snapshots'] == preview['skipped_unweighted_emojis'] == 0
    assert await migration.convert_guild(test_guild, dry_run=False) == preview
    fetch.assert_not_awaited()
    assert await convert_repos['sb'].get(msg_id) == excluded
    for original in (msg_id, reply_target_msg_id):
        assert await convert_repos['entry'].get(original) is None
        assert await convert_repos['reaction'].list_for_message(original) == []
    assert (await convert_repos['entry'].get(msg_id_bot_reply)).starboard_message_id == sb_post_id + 1


@pytest.mark.parametrize('exclusions', [{str(msg_id): None}, {str(msg_id): str(sb_post_id + 1)}, {str(reply_target_msg_id): None}, {str(msg_id): str(sb_post_id)}])
async def test_exclusions_reject_stale_or_shared_links_before_writes(convert_repos, exclusions):
    from nova_core.ccboard.migration import ConversionBlockedError, convert_guild

    cfg = convert_repos['cfg']
    cfg.starboard.enabled = cfg.ccboard.enabled = False
    cfg.ccboard.migration_exclusions = exclusions
    await convert_repos['sb'].upsert(_starred(msg_id))
    await convert_repos['sb'].upsert(_starred(msg_id_bot_reply))
    for dry_run in (True, False):
        with pytest.raises(ConversionBlockedError, match='excluded'):
            await convert_guild(test_guild, dry_run=dry_run)
    assert not await convert_repos['entry'].has_guild_data(test_guild)
    assert not await convert_repos['reaction'].has_guild_data(test_guild)


async def test_bot_reply_skips_credited_voter_and_keeps_post(convert_repos, monkeypatch):
    from unittest.mock import AsyncMock

    from nova_core.ccboard import migration

    cfg = convert_repos['cfg']
    cfg.starboard.enabled = cfg.ccboard.enabled = False
    fetch = AsyncMock()
    monkeypatch.setattr(migration, '_fetch_message_from_discord', fetch)
    await convert_repos['msg'].upsert(_message(reply_target_msg_id, author_id=reply_target_user))
    await convert_repos['msg'].upsert(_message(msg_id_bot_reply, author_id=author_bot, bot=True, reply_to=reply_target_msg_id))
    legacy = _starred(msg_id_bot_reply, author_id=author_bot, reactions={'⭐': [reply_target_user, user_1]}, super_reactions={'⭐': [reply_target_user]})
    await convert_repos['sb'].upsert(legacy)

    preview = await migration.convert_guild(test_guild)
    assert preview['skipped_self_votes'] == preview['reactions_migrated'] == preview['collapsed_votes'] == 1
    assert preview['linked_below_threshold'] == 1
    assert preview['unresolved_bot_replies'] == 0
    assert await migration.convert_guild(test_guild, dry_run=False) == preview
    fetch.assert_not_awaited()

    entry = await convert_repos['entry'].get(msg_id_bot_reply)
    assert entry.author_id == entry.snapshot.author.id == author_bot
    assert entry.effective_author_id == reply_target_user
    assert entry.starboard_message_id == sb_post_id
    assert entry.net_points == entry.positive_points == 1
    votes = await convert_repos['reaction'].list_for_message(msg_id_bot_reply)
    assert [(vote.user_id, vote.author_id) for vote in votes] == [(user_1, author_bot)]
    assert await convert_repos['entry'].leaderboard_most_stars(test_guild) == [{'_id': reply_target_user, 'total_stars': 1}]
    assert await convert_repos['sb'].get(msg_id_bot_reply) == legacy


@pytest.mark.parametrize('available', [True, False])
async def test_bot_credit_fallback_only_on_apply(convert_repos, monkeypatch, available):
    from unittest.mock import AsyncMock

    from nova_core.ccboard import migration

    cfg = convert_repos['cfg']
    cfg.starboard.enabled = cfg.ccboard.enabled = False
    await convert_repos['msg'].upsert(_message(msg_id_bot_reply, author_id=author_bot, bot=True, reply_to=reply_target_msg_id))
    await convert_repos['sb'].upsert(_starred(msg_id_bot_reply, author_id=author_bot, reactions={'⭐': [reply_target_user]}))
    target = _message(reply_target_msg_id, author_id=reply_target_user) if available else None
    fetch = AsyncMock(return_value=target)
    monkeypatch.setattr(migration, '_fetch_message_from_discord', fetch)
    preview = await migration.convert_guild(test_guild)
    fetch.assert_not_awaited()
    assert preview['unresolved_bot_replies'] == preview['reactions_migrated'] == 1
    applied = await migration.convert_guild(test_guild, dry_run=False)
    fetch.assert_awaited_once_with(reply_target_msg_id, msg_channel, test_guild)
    entry = await convert_repos['entry'].get(msg_id_bot_reply)
    assert entry.effective_author_id == (reply_target_user if available else None)
    assert applied['skipped_self_votes'] == int(available)
    assert entry.net_points == applied['unresolved_bot_replies'] == applied['reactions_migrated'] == int(not available)


async def test_human_reply_keeps_target_vote_and_skips_own_vote(convert_repos):
    from nova_core.ccboard import migration

    cfg = convert_repos['cfg']
    cfg.starboard.enabled = cfg.ccboard.enabled = False
    await convert_repos['msg'].upsert(_message(reply_target_msg_id, author_id=reply_target_user))
    await convert_repos['msg'].upsert(_message(msg_id, reply_to=reply_target_msg_id))
    await convert_repos['sb'].upsert(_starred(msg_id, reactions={'⭐': [reply_target_user, author_a]}))
    preview = await migration.convert_guild(test_guild)
    assert preview['skipped_self_votes'] == preview['reactions_migrated'] == 1
    assert await migration.convert_guild(test_guild, dry_run=False) == preview
    entry = await convert_repos['entry'].get(msg_id)
    assert entry.effective_author_id is None
    assert entry.author_id == author_a
    assert [vote.user_id for vote in await convert_repos['reaction'].list_for_message(msg_id)] == [reply_target_user]


@pytest.mark.parametrize('reviewed', [True, False])
async def test_standalone_bot_keeps_message_rank_without_personal_credit(convert_repos, monkeypatch, reviewed):
    from unittest.mock import AsyncMock

    from nova_core.ccboard import migration

    cfg = convert_repos['cfg']
    cfg.starboard.enabled = cfg.ccboard.enabled = False
    if reviewed:
        cfg.ccboard.standalone_bot_posts = [str(msg_id_bot_reply)]
    target = reply_target_msg_id if reviewed else None
    await convert_repos['msg'].upsert(_message(msg_id_bot_reply, author_id=author_bot, bot=True, reply_to=target))
    await convert_repos['sb'].upsert(_starred(msg_id_bot_reply, author_id=author_bot, reactions={'⭐': [reply_target_user, user_1]}))
    fetch = AsyncMock(return_value=_message(reply_target_msg_id, author_id=reply_target_user))
    monkeypatch.setattr(migration, '_fetch_message_from_discord', fetch)
    preview = await migration.convert_guild(test_guild)
    assert preview['reviewed_standalone_posts'] == int(reviewed)
    assert preview['unresolved_bot_replies'] == preview['skipped_self_votes'] == 0
    assert await migration.convert_guild(test_guild, dry_run=False) == preview
    fetch.assert_not_awaited()
    repo = convert_repos['entry']
    entry = await repo.get(msg_id_bot_reply)
    assert entry.author_id == entry.snapshot.author.id == author_bot
    assert entry.effective_author_id is None
    assert entry.reply_snapshot is None
    assert entry.positive_points == entry.net_points == 2
    assert entry.starboard_message_id == sb_post_id
    assert await repo.leaderboard_top_messages(test_guild) == [entry]
    assert await repo.leaderboard_most_stars(test_guild) == []
    assert await repo.leaderboard_most_starred(test_guild) == []
    assert await repo.recent_authors(test_guild, limit=3) == [None]
    assert await repo.get_random(test_guild, author_id=author_bot) is None
    assert await repo.get_random(test_guild) == entry


async def test_signed_thresholds_match_preview_and_stored_scores(convert_repos):
    from nova_core.ccboard import migration

    cfg = convert_repos['cfg']
    cfg.starboard.enabled = cfg.ccboard.enabled = False
    cfg.ccboard.emojis = {'⭐': 5, 'up': 2, 'down': -2}
    cfg.ccboard.super_bonus = 0
    cfg.ccboard.threshold = 6
    cfg.ccboard.negative_threshold = -6
    voters = [user_1, user_2, user_3]
    cases = [
        ({'down': voters}, None, -6, 0),
        ({'down': voters, 'up': [reply_target_user]}, sb_post_id, -4, 2),
        ({'up': voters, 'down': [reply_target_user]}, None, 4, 6),
        ({'⭐': [user_1]}, None, 5, 5),
        ({'down': voters}, sb_post_id + 1, -6, 0),
        ({'down': voters, 'up': [reply_target_user]}, None, -4, 2),
    ]
    for index, (reactions, post, _, _) in enumerate(cases):
        await convert_repos['sb'].upsert(_starred(msg_id + index, reactions=reactions, starboard_message_id=post))
        await convert_repos['msg'].upsert(_message(msg_id + index))

    preview = await migration.convert_guild(test_guild)
    assert preview['qualified_by_negative_score'] == 4
    assert preview['linked_below_threshold'] == 0
    assert preview['unlinked_above_threshold'] == 3
    assert await migration.convert_guild(test_guild, dry_run=False) == preview
    for index, (_, post, net, positive) in enumerate(cases):
        entry = await convert_repos['entry'].get(msg_id + index)
        assert (entry.net_points, entry.positive_points, entry.starboard_message_id) == (net, positive, post)


async def test_super_downvotes_qualify_at_negative_threshold(convert_repos):
    from nova_core.ccboard import migration

    cfg = convert_repos['cfg']
    cfg.starboard.enabled = cfg.ccboard.enabled = False
    cfg.ccboard.emojis = {'⭐': 5, 'down': -2}
    cfg.ccboard.super_bonus = 1
    cfg.ccboard.threshold = 6
    cfg.ccboard.negative_threshold = -6
    await convert_repos['sb'].upsert(_starred(msg_id, reactions={'⭐': [user_1]}, super_reactions={'down': [user_2, user_3]}, starboard_message_id=None))
    await convert_repos['msg'].upsert(_message(msg_id))
    preview = await migration.convert_guild(test_guild)
    assert preview['qualified_by_negative_score'] == preview['unlinked_above_threshold'] == 1
    assert await migration.convert_guild(test_guild, dry_run=False) == preview
    entry = await convert_repos['entry'].get(msg_id)
    assert (entry.positive_points, entry.net_points) == (5, -1)


async def test_resume_interrupted_vote_copy(convert_repos, monkeypatch):
    from unittest.mock import AsyncMock

    from nova_core.ccboard import maintenance, migration

    cfg = convert_repos['cfg']
    cfg.starboard.enabled = cfg.ccboard.enabled = False
    for original in (msg_id_bot_reply, msg_id):
        await convert_repos['sb'].upsert(_starred(original, reactions={'⭐': [user_1, user_2]}))
        await convert_repos['msg'].upsert(_message(original))
    preview = await migration.convert_guild(test_guild)
    upsert = convert_repos['reaction'].upsert_active
    sleep = AsyncMock()
    monkeypatch.setattr(maintenance, 'sleep', sleep)

    async def interrupt(doc):
        await upsert(doc)
        if doc.message_id == msg_id_bot_reply:
            raise TimeoutError

    monkeypatch.setattr(convert_repos['reaction'], 'upsert_active', interrupt)
    with pytest.raises(TimeoutError):
        await migration.convert_guild(test_guild, dry_run=False)
    status = await maintenance.status(test_guild)
    assert (status['state'], status['completed'], status['total']) == ('interrupted', 1, 2)
    assert 'pending' not in status
    cfg.ccboard.threshold += 1
    with pytest.raises(migration.ConversionBlockedError, match='source changed'):
        await migration.convert_guild(test_guild, dry_run=False, resume=True)
    cfg.ccboard.threshold -= 1
    await convert_repos['sb'].upsert(_starred(msg_id))
    with pytest.raises(migration.ConversionBlockedError, match='source changed'):
        await migration.convert_guild(test_guild, dry_run=False, resume=True)
    await convert_repos['sb'].upsert(_starred(msg_id, reactions={'⭐': [user_1, user_2]}))
    await convert_repos['entry'].set_points(msg_id, net_points=0, positive_points=2)
    with pytest.raises(migration.ConversionBlockedError, match='destination changed'):
        await migration.convert_guild(test_guild, dry_run=False, resume=True)
    await convert_repos['entry'].set_points(msg_id, net_points=2, positive_points=2)
    writes = AsyncMock(wraps=upsert)
    monkeypatch.setattr(convert_repos['reaction'], 'upsert_active', writes)
    monkeypatch.setattr(migration, '_resolve_snapshots', AsyncMock(side_effect=AssertionError))
    assert await migration.convert_guild(test_guild, dry_run=False, resume=True) == preview
    assert [call.args[0].message_id for call in writes.await_args_list] == [msg_id_bot_reply, msg_id_bot_reply]
    assert (await convert_repos['entry'].get(msg_id_bot_reply)).net_points == 2
    assert len(await convert_repos['reaction'].list_for_message(msg_id_bot_reply)) == 2
    assert (await maintenance.status(test_guild))['state'] == 'complete'
    assert [call.args[0] for call in sleep.await_args_list] == [0.05] * 3
    with pytest.raises(migration.ConversionBlockedError, match='no interrupted'):
        await migration.convert_guild(test_guild, dry_run=False, resume=True)


@pytest.mark.parametrize('legacy_order', [False, True])
async def test_linked_only_resumes_without_publishing(convert_repos, monkeypatch, legacy_order, public_channels):
    from unittest.mock import AsyncMock, MagicMock

    import discord

    from nova_core.ccboard import maintenance, migration, repositories

    cfg = convert_repos['cfg']
    cfg.starboard.enabled = cfg.ccboard.enabled = False
    posts = [sb_post_id + 3, sb_post_id + 1, sb_post_id + 2, sb_post_id, None]
    for offset, post in enumerate(posts):
        await convert_repos['sb'].upsert(_starred(msg_id + offset, starboard_message_id=post, reactions={'⭐': [user_1, user_2] if offset else [user_1]}))
        await convert_repos['msg'].upsert(_message(msg_id + offset))
    await migration.convert_guild(test_guild, dry_run=False)
    channel = public_channels(cfg.ccboard.channel_id)
    monkeypatch.setattr(maintenance.bot, 'get_channel', lambda cid: channel if cid == channel.id else public_channels(cid))
    response = MagicMock()
    edit = AsyncMock(side_effect=[None, TimeoutError, discord.NotFound(response, 'missing'), discord.Forbidden(response, 'forbidden')])
    channel.get_partial_message.return_value.edit = edit
    with monkeypatch.context() as initial_run:
        if legacy_order:
            initial_run.setattr(repositories, '_BOARD_ORDER', [('message_id', 1)])
        with pytest.raises(TimeoutError):
            await maintenance.start(test_guild, 'linked', resume=False, background=False)
    status = await maintenance.status(test_guild)
    assert (status['completed'], status['total']) == (1, 4)
    assert edit.await_args_list[0].kwargs['content'].startswith('**1 stars** | ')
    assert edit.await_args_list[0].kwargs['embeds']
    cfg.ccboard.display_names = {'123': 'Edited'}
    with pytest.raises(migration.ConversionBlockedError, match='source changed'):
        await maintenance.start(test_guild, 'linked', resume=True, background=False)
    cfg.ccboard.display_names = {}
    await convert_repos['entry'].set_starboard_message(msg_id + 3, None)
    result = await maintenance.start(test_guild, 'linked', resume=True, background=False)
    assert result['stats'] == {'edited': 1, 'missing': 1, 'forbidden': 1, 'changed': 1, 'excluded': 0}
    assert result['completed'] == 4
    expected = [3, 1, 1, 2] if legacy_order else [3, 2, 2, 1]
    assert [call.args[0] for call in channel.get_partial_message.call_args_list] == [sb_post_id + offset for offset in expected]
    channel.send.assert_not_called()
    channel.get_partial_message.return_value.reply.assert_not_called()
    for offset, post in enumerate(posts):
        entry = await convert_repos['entry'].get(msg_id + offset)
        assert not entry.is_dirty
        assert entry.starboard_message_id == (None if offset == 3 else post)


async def test_scheduler_and_checkpoint_ownership(convert_repos):
    import asyncio

    from nova_core.ccboard import maintenance, migration
    from nova_core.tasks import scheduler

    cfg = convert_repos['cfg']
    cfg.starboard.enabled = cfg.ccboard.enabled = False
    assert await maintenance.status(test_guild) == {'state': 'idle'}
    result = await maintenance.start(test_guild, 'convert', resume=False)
    assert result['state'] == 'running'
    with pytest.raises(migration.ConversionBlockedError, match='already running'):
        await maintenance.start(test_guild, 'linked', resume=False)
    await asyncio.gather(*scheduler._jobs)
    assert (await maintenance.status(test_guild))['state'] == 'complete'
    repo = maintenance._repo()
    assert not await repo.save(test_guild, {'state': 'interrupted'}, previous=None)
    assert not await repo.save(test_guild, {'state': 'interrupted'}, previous='stale')
    assert (await maintenance.status(test_guild))['state'] == 'complete'


@pytest.mark.parametrize('is_bot', [False, True])
async def test_forward_source_is_not_a_reply_or_credit_target(convert_repos, monkeypatch, is_bot):
    from unittest.mock import AsyncMock

    from nova_core.ccboard import migration

    cfg = convert_repos['cfg']
    cfg.starboard.enabled = cfg.ccboard.enabled = False
    original = _message(msg_id, bot=is_bot, reply_to=reply_target_msg_id)
    original.content.forwarded = True
    await convert_repos['msg'].upsert(original)
    await convert_repos['sb'].upsert(_starred(msg_id, reactions={'⭐': [reply_target_user]}))
    fetch = AsyncMock(return_value=_message(reply_target_msg_id, author_id=reply_target_user))
    monkeypatch.setattr(migration, '_fetch_message_from_discord', fetch)
    preview = await migration.convert_guild(test_guild)
    assert preview['unresolved_bot_replies'] == 0
    assert await migration.convert_guild(test_guild, dry_run=False) == preview
    fetch.assert_not_awaited()
    entry = await convert_repos['entry'].get(msg_id)
    assert entry.snapshot.content.forwarded
    assert entry.reply_snapshot is entry.effective_author_id is None
    assert entry.net_points == 1


@pytest.mark.parametrize('kind', ['display', 'board', 'old_display', 'other_bot'])
async def test_reply_quotes_original_behind_board_message(convert_repos, monkeypatch, kind):
    from types import SimpleNamespace

    from nova_core.ccboard import migration
    from nova_core.ccboard.builder import build_embeds
    from nova_core.client import core

    cfg = convert_repos['cfg']
    cfg.starboard.enabled = cfg.ccboard.enabled = False
    monkeypatch.setattr(core, 'bot', SimpleNamespace(user=SimpleNamespace(id=author_bot), get_user=lambda _: None))
    original = _message(reply_target_msg_id, author_id=reply_target_user)
    original.author.name = 'Original'
    original.content.text = 'original words'
    original.content.attachments = [{'url': 'https://example.org/photo.png'}]
    wrapper = _message(sb_post_id, author_id=author_bot if kind != 'other_bot' else author_bot + 1, bot=True)
    url = f'https://discord.com/channels/{test_guild}/{msg_channel}/{reply_target_msg_id}'
    wrapper.content.text = f'⭐ **4** | {url}'
    if kind == 'display':
        wrapper.refs.starboard_post = original.message_id
    for doc in (original, wrapper, _message(msg_id, reply_to=sb_post_id)):
        await convert_repos['msg'].upsert(doc)
    await convert_repos['sb'].upsert(_starred(msg_id, reactions={'⭐': [reply_target_user, author_a]}, starboard_message_id=None))
    await convert_repos['sb'].upsert(_starred(reply_target_msg_id, author_id=reply_target_user, starboard_message_id=sb_post_id if kind == 'board' else None))

    preview = await migration.convert_guild(test_guild)
    assert await migration.convert_guild(test_guild, dry_run=False) == preview
    entry = await convert_repos['entry'].get(msg_id)
    assert entry.snapshot.refs.reply_to == sb_post_id
    assert entry.net_points == 1
    assert entry.effective_author_id is None
    assert entry.starboard_message_id is None
    if kind == 'other_bot':
        assert entry.reply_snapshot == wrapper
    else:
        assert entry.reply_snapshot == original
        quote, main = build_embeds(entry, cfg.ccboard)
        assert quote.author.name == 'replying to Original'
        assert quote.author.url == url
        assert quote.description == 'original words'
        assert quote.image.url == 'https://example.org/photo.png'
        assert main.description == 'hello world'


async def test_conversion_recovers_image_only_original(convert_repos, monkeypatch):
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    import discord

    from nova_core.ccboard import migration
    from nova_core.ccboard.builder import build_embeds
    from nova_core.client.core import bot

    cfg = convert_repos['cfg']
    cfg.starboard.enabled = cfg.ccboard.enabled = False
    await convert_repos['sb'].upsert(_starred(msg_id, starboard_message_id=None))
    channel = MagicMock(spec=discord.TextChannel)
    channel.id = msg_channel
    channel.guild = MagicMock(id=test_guild, unavailable=False)
    channel.permissions_for.return_value.read_messages = True
    image = SimpleNamespace(filename='photo.png', content_type='image/png', url='https://example.org/photo.png', size=100)
    message = SimpleNamespace(
        id=msg_id,
        channel=channel,
        guild=SimpleNamespace(id=test_guild, default_role=None),
        author=SimpleNamespace(id=author_a, name='Author', bot=False),
        reference=None,
        content='',
        attachments=[image],
        snapshots=[],
        stickers=[],
        embeds=[],
        pinned=False,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        edited_at=None,
    )
    channel.fetch_message = AsyncMock(return_value=message)
    monkeypatch.setattr(bot, 'get_channel', lambda _: channel)
    preview = await migration.convert_guild(test_guild)
    assert preview['missing_snapshots'] == 1
    channel.fetch_message.assert_not_awaited()
    result = await migration.convert_guild(test_guild, dry_run=False)
    assert result['discord_fetched'] == 1
    assert result['placeholder'] == 0
    channel.fetch_message.assert_awaited_once_with(msg_id)
    entry = await convert_repos['entry'].get(msg_id)
    assert entry.starboard_message_id is None
    assert not entry.is_dirty
    (embed,) = build_embeds(entry, cfg.ccboard)
    assert embed.image.url == image.url
    assert embed.author.url == f'https://discord.com/channels/{test_guild}/{msg_channel}/{msg_id}'


async def test_linked_votes_survive_conversion_and_live_removal(convert_repos):
    from nova_core.ccboard import migration, watcher

    guild = convert_repos['cfg']
    cfg = guild.ccboard
    guild.starboard.enabled = cfg.enabled = False
    cfg.account_links = {str(user_2): str(user_1), str(user_3): str(author_a)}
    cfg.emojis = {'⭐': 5, '💀': -2}
    cfg.threshold = 6
    cfg.super_bonus = 1
    await convert_repos['msg'].upsert(_message(msg_id))
    await convert_repos['sb'].upsert(_starred(msg_id, reactions={'💀': [user_1], '⭐': [user_3]}, super_reactions={'⭐': [user_2]}, starboard_message_id=None))
    preview = await migration.convert_guild(test_guild)
    assert preview['linked_votes_suppressed'] == preview['skipped_self_votes'] == preview['unlinked_above_threshold'] == 1
    assert await migration.convert_guild(test_guild, dry_run=False) == preview
    entries = convert_repos['entry']
    reactions = convert_repos['reaction']
    entry = await entries.get(msg_id)
    assert entry.net_points == entry.positive_points == 6
    assert {r.user_id for r in await reactions.list_for_message(msg_id)} == {user_1, user_2}
    assert await reactions.leaderboard_most_given(test_guild, cfg=cfg) == [{'_id': user_1, 'total_given': 1}]
    cfg.enabled = True
    await watcher.handle_reaction_remove(test_guild, msg_channel, msg_id, user_2, '⭐')
    entry = await entries.get(msg_id)
    assert (entry.net_points, entry.positive_points) == (-2, 0)
    await watcher.handle_reaction_add(test_guild, msg_channel, msg_id, user_2, '⭐', False, False)
    assert (await entries.get(msg_id)).net_points == 5
    await watcher.handle_reaction_remove(test_guild, msg_channel, msg_id, user_1, '💀')
    assert (await entries.get(msg_id)).net_points == 5


async def test_account_links_rescore_history_and_combine_before_ranking(convert_repos):
    from nova_core.ccboard import migration
    from nova_core.ccboard.manager import ManagerTask

    guild = convert_repos['cfg']
    cfg = guild.ccboard
    guild.starboard.enabled = cfg.enabled = False
    for offset, author in enumerate((author_a, user_1, user_2)):
        mid = msg_id + offset
        await convert_repos['msg'].upsert(_message(mid, author_id=author))
        await convert_repos['sb'].upsert(_starred(mid, author_id=author, reactions={'⭐': [user_3, reply_target_user, author_a]}, starboard_message_id=sb_post_id + offset if offset != 2 else None))
    await migration.convert_guild(test_guild, dry_run=False)
    entries = convert_repos['entry']
    reactions = convert_repos['reaction']
    manager = ManagerTask()
    cfg.enabled = True
    cfg.account_links = {str(user_1): str(author_a), str(reply_target_user): str(user_3)}
    await manager._refresh_links(test_guild, cfg)
    records = [await entries.get(msg_id + i) for i in range(3)]
    assert [entry.net_points for entry in records] == [1, 1, 2]
    assert [entry.is_dirty for entry in records] == [True, True, False]
    assert records[1].snapshot.author.id == user_1
    assert await entries.leaderboard_most_starred(test_guild, limit=1, cfg=cfg) == [{'_id': author_a, 'starred_messages': 2}]
    received = await entries.leaderboard_most_stars(test_guild, cfg=cfg)
    assert {row['_id']: row['total_stars'] for row in received} == {author_a: 2, user_2: 2}
    assert await reactions.leaderboard_most_given(test_guild, cfg=cfg) == [{'_id': user_3, 'total_given': 3}, {'_id': author_a, 'total_given': 1}]
    cfg.account_links = {}
    await ManagerTask()._refresh_links(test_guild, cfg)
    assert [(await entries.get(msg_id + i)).net_points for i in range(3)] == [2, 3, 3]


async def test_override_corrects_original_reply_post_and_votes(convert_repos):
    from nova_core.ccboard import migration

    guild = convert_repos['cfg']
    guild.starboard.enabled = guild.ccboard.enabled = False
    old = _starred(msg_id, reactions={'⭐': [user_1, user_2]}, starboard_message_id=None)
    await convert_repos['sb'].upsert(old)
    original = _message(msg_id_bot_reply, author_id=author_bot, bot=True)
    original.channel_id += 1
    post = _message(sb_post_id, author_id=author_bot, bot=True)
    post.channel_id = sb_channel
    post.content.text = f'⭐ **4** | https://discord.com/channels/{test_guild}/{original.channel_id}/{original.message_id}'
    for message in (post, original, _message(reply_target_msg_id, author_id=reply_target_user)):
        await convert_repos['msg'].upsert(message)
    guild.ccboard.migration_overrides = {
        str(msg_id): {
            'expected_post_id': None,
            'original_id': str(msg_id_bot_reply),
            'reply_to': str(reply_target_msg_id),
            'post_id': str(sb_post_id),
            'votes': {str(user_1): None, str(user_2): {'emoji': '💀'}, str(user_3): {'emoji': '⭐', 'is_super': True}, str(reply_target_user): {'emoji': '⭐'}},
        }
    }
    preview = await migration.convert_guild(test_guild)
    assert preview['overridden_entries'] == preview['removed_votes'] == preview['replaced_votes'] == 1
    assert preview['added_votes'] == 2
    assert preview['linked_posts'] == preview['skipped_self_votes'] == 1
    assert not await convert_repos['entry'].has_guild_data(test_guild)
    assert await migration.convert_guild(test_guild, dry_run=False) == preview
    entry = await convert_repos['entry'].get(msg_id_bot_reply)
    assert entry.channel_id == original.channel_id
    assert entry.author_id == author_bot
    assert entry.effective_author_id == reply_target_user
    assert entry.snapshot.refs.reply_to == entry.reply_snapshot.message_id == reply_target_msg_id
    assert entry.starboard_message_id == sb_post_id
    assert (entry.net_points, entry.positive_points, entry.is_dirty) == (2, 3, False)
    assert await convert_repos['entry'].get(msg_id) is None
    assert await convert_repos['sb'].get(msg_id) == old
    assert await convert_repos['msg'].get(msg_id_bot_reply) == original


async def test_override_merges_once_and_resumes(convert_repos, monkeypatch):
    from unittest.mock import AsyncMock

    from nova_core.ccboard import migration

    guild = convert_repos['cfg']
    guild.starboard.enabled = guild.ccboard.enabled = False
    duplicate = _starred(msg_id, reactions={'⭐': [user_1, user_2]}, starboard_message_id=None)
    retained = _starred(msg_id_bot_reply, reactions={'⭐': [user_1], '💀': [user_3]})
    for row in (duplicate, retained):
        await convert_repos['sb'].upsert(row)
    await convert_repos['msg'].upsert(_message(msg_id_bot_reply))
    guild.ccboard.migration_overrides = {str(msg_id): {'expected_post_id': None, 'merge_into': str(msg_id_bot_reply)}}
    preview = await migration.convert_guild(test_guild)
    assert preview['merged_entries'] == preview['entries_processed'] == preview['merge_overlap_votes'] == 1
    assert preview['reactions_migrated'] == 3
    with monkeypatch.context() as context:
        context.setattr(convert_repos['entry'], 'set_points', AsyncMock(side_effect=TimeoutError))
        with pytest.raises(TimeoutError):
            await migration.convert_guild(test_guild, dry_run=False)
    await convert_repos['sb'].upsert(_starred(msg_id, reactions={'⭐': [user_2]}, starboard_message_id=None))
    with pytest.raises(migration.ConversionBlockedError, match='source changed'):
        await migration.convert_guild(test_guild, dry_run=False, resume=True)
    await convert_repos['sb'].upsert(duplicate)
    assert await migration.convert_guild(test_guild, dry_run=False, resume=True) == preview
    entry = await convert_repos['entry'].get(msg_id_bot_reply)
    assert (entry.net_points, entry.positive_points, entry.starboard_message_id) == (1, 2, sb_post_id)
    assert await convert_repos['entry'].get(msg_id) is None
    assert await convert_repos['sb'].get(msg_id_bot_reply) == retained
    assert len(await convert_repos['reaction'].list_for_message(msg_id_bot_reply)) == 3


@pytest.mark.parametrize('case', ['stale', 'excluded', 'duplicate', 'wrong_guild', 'wrong_channel', 'unknown_vote', 'conflict', 'linked_merge', 'missing', 'remove_absent'])
async def test_override_blocked_before_writes(convert_repos, case):
    from nova_core.ccboard import migration

    guild = convert_repos['cfg']
    guild.starboard.enabled = guild.ccboard.enabled = False
    await convert_repos['sb'].upsert(_starred(msg_id))
    await convert_repos['sb'].upsert(_starred(msg_id_bot_reply, reactions={'💀': [user_1]}, starboard_message_id=None))
    target = _message(reply_target_msg_id, bot=True)
    if case == 'wrong_guild':
        target.guild_id += 1
    await convert_repos['msg'].upsert(target)
    change = {
        'stale': {'reply_to': None, 'expected_post_id': str(sb_post_id)},
        'excluded': {'post_id': str(sb_post_id)},
        'duplicate': {'original_id': str(msg_id)},
        'wrong_guild': {'original_id': str(reply_target_msg_id)},
        'wrong_channel': {'post_id': str(reply_target_msg_id)},
        'unknown_vote': {'votes': {str(user_1): {'emoji': 'unknown'}}},
        'conflict': {'merge_into': str(msg_id)},
        'linked_merge': {'merge_into': str(msg_id_bot_reply), 'expected_post_id': str(sb_post_id)},
        'missing': {'merge_into': str(reply_target_msg_id)},
        'remove_absent': {'votes': {str(user_3): None}},
    }[case]
    if case == 'excluded':
        guild.ccboard.migration_exclusions = {str(msg_id): str(sb_post_id)}
    source = msg_id if case == 'linked_merge' else msg_id_bot_reply
    guild.ccboard.migration_overrides = {str(source): {'expected_post_id': None, **change}}
    for dry_run in (True, False):
        with pytest.raises(migration.ConversionBlockedError):
            await migration.convert_guild(test_guild, dry_run=dry_run)
    assert not await convert_repos['entry'].has_guild_data(test_guild)
    assert not await convert_repos['reaction'].has_guild_data(test_guild)


def _recovery_channel(cfg, page, last):
    from unittest.mock import AsyncMock, MagicMock

    import discord

    class Channel(discord.TextChannel):
        def __init__(self):
            self.id = msg_channel
            self.guild = MagicMock(id=cfg.id, unavailable=False)
            self._state = MagicMock()

        def permissions_for(self, member):
            return discord.Permissions(view_channel=True, read_message_history=True)

        async def _get_channel(self):
            return self

    channel = Channel()
    http = channel._state.http
    http.logs_from = AsyncMock(side_effect=[page, TimeoutError, last])
    channel._state.create_message.side_effect = lambda channel, data: MagicMock(id=int(data['id']), guild=channel.guild, channel=channel, reference=None, snapshots=[], reactions=[MagicMock(emoji='⭐')] if data in last else [])
    reaction = MagicMock(emoji='⭐')
    reaction.count_details.burst = 0
    reaction.count_details.normal = 3
    reaction.users.return_value.__aiter__.return_value = [MagicMock(id=user, bot=False) for user in (user_1, user_2, user_3)]
    channel.fetch_message = AsyncMock(return_value=MagicMock(reactions=[reaction]))
    return channel


@pytest.mark.parametrize('dry_run', [True, False])
async def test_recovery_resumes_within_channel(convert_repos, monkeypatch, dry_run):
    """use pycord history and a durable checkpoint with only Discord transport stubbed."""
    import asyncio
    from datetime import UTC, datetime, timedelta

    import discord

    from nova_core.ccboard import maintenance, migration
    from nova_core.ccboard.documents import BoardEntryDocument
    from nova_core.tasks import scheduler

    cfg = convert_repos['cfg']
    cfg.starboard.enabled = False
    cfg.ccboard.account_links = {str(user_2): str(user_1)}
    await convert_repos['entry'].upsert(BoardEntryDocument(message_id=msg_id, guild_id=test_guild, channel_id=msg_channel, author_id=author_a, snapshot=_message(msg_id)))
    first = discord.utils.time_snowflake(datetime.now(UTC) - timedelta(days=1))
    page = [{'id': str(first + i)} for i in reversed(range(100))]
    future = discord.utils.time_snowflake(datetime.now(UTC) + timedelta(days=1))
    last = [{'id': str(future)}, {'id': str(first + 100)}]
    await convert_repos['msg'].upsert(_message(first + 100))

    channel = _recovery_channel(cfg, page, last)
    http = channel._state.http
    monkeypatch.setattr(maintenance.bot, 'get_channel', lambda _: channel)
    with pytest.raises(TimeoutError):
        await maintenance.start(test_guild, 'recover', resume=False, dry_run=dry_run, background=False)
    status = await maintenance.status(test_guild)
    assert status['state'] == 'interrupted'
    assert status['completed'] == 0
    assert status['stats']['messages'] == 100
    assert 'recovery' not in status
    with pytest.raises(migration.ConversionBlockedError, match='confirmation mode'):
        await maintenance.start(test_guild, 'recover', resume=True, dry_run=not dry_run)
    with pytest.raises(migration.ConversionBlockedError, match='partial work'):
        await maintenance.start(test_guild, 'linked', resume=False)
    progress = await maintenance.start(test_guild, 'recover', resume=True, dry_run=dry_run)
    assert progress['state'] == 'running'
    assert progress['dry_run'] is dry_run
    await asyncio.gather(*scheduler._jobs)
    status = await maintenance.status(test_guild)
    assert status['state'] == 'complete'
    assert status['completed'] == status['total'] == 1
    assert status['stats']['messages'] == 101
    assert status['stats']['untracked'] == status['stats']['scanned'] == 1
    assert status['stats']['would_create' if dry_run else 'created'] == 1
    assert [call.kwargs['after'] for call in http.logs_from.await_args_list[1:]] == [first + 99, first + 99]
    recovered = await convert_repos['entry'].get(first + 100)
    if dry_run:
        assert recovered is None
    else:
        assert recovered.is_dirty
        assert recovered.net_points == recovered.positive_points == 2


async def test_duplicate_audit_preserves_entries_and_active_votes(convert_repos):
    from nova_core.ccboard.auditor import duplicate_report
    from nova_core.ccboard.migration import job_convert_starboard_to_ccboard

    await convert_repos['sb'].upsert(_starred(msg_id))
    await convert_repos['sb'].upsert(_starred(sb_post_id, starboard_message_id=sb_post_id + 1, reactions={'⭐': [user_1, user_2]}))
    for key in (msg_id, sb_post_id):
        await convert_repos['msg'].upsert(_message(key))
    await job_convert_starboard_to_ccboard(test_guild)
    entries = convert_repos['entry']
    votes = convert_repos['reaction']
    before = await entries.all_for_guild(test_guild)
    active = await votes.guild_votes(test_guild)
    report = await duplicate_report(convert_repos['cfg'], author_a)
    assert len(report['duplicates']) == 1
    assert report['duplicates'][0]['votes'] == {'additional': {str(user_2): 1}, 'overlap': 1, 'conflicts': {}, 'ignored': 0}
    assert await entries.all_for_guild(test_guild) == before
    assert await votes.guild_votes(test_guild) == active
    assert await entries.duplicate_audit_rows(test_guild + 1) == {}


async def test_clearing_copy_keeps_votes_from_original(convert_repos):
    from nova_core.ccboard.migration import job_convert_starboard_to_ccboard

    await convert_repos['sb'].upsert(_starred(msg_id, reactions={'⭐': [user_1, user_2]}))
    await convert_repos['msg'].upsert(_message(msg_id))
    await job_convert_starboard_to_ccboard(test_guild)
    repo = convert_repos['reaction']
    vote = await repo.get_active(msg_id, user_2)
    vote.source_message_id = sb_post_id
    await repo.upsert_active(vote)
    assert await repo.soft_delete_all_for_message(msg_id, source_message_id=sb_post_id, emoji_str='💀', now=_now()) == 0
    assert await repo.soft_delete_all_for_message(msg_id, source_message_id=sb_post_id, now=_now()) == 1
    assert await repo.get_active(msg_id, user_1) is not None
    assert await repo.soft_delete_all_for_message(msg_id, now=_now()) == 1


async def test_duplicate_removal_retains_original_votes_and_checkpoint(convert_repos, monkeypatch):
    """use real repositories for removal, retaining the legitimate board link for future redirects."""
    from unittest.mock import MagicMock

    from nova_core.ccboard import auditor, duplicates, maintenance
    from nova_core.ccboard.documents import BoardEntryDocument
    from nova_core.ccboard.migration import ConversionBlockedError, job_convert_starboard_to_ccboard

    guild = convert_repos['cfg']
    await convert_repos['sb'].upsert(_starred(msg_id))
    await convert_repos['msg'].upsert(_message(msg_id))
    await job_convert_starboard_to_ccboard(test_guild)
    entries = convert_repos['entry']
    votes = convert_repos['reaction']
    original = await entries.get(msg_id)
    nested = BoardEntryDocument(message_id=sb_post_id, channel_id=sb_channel, author_id=author_bot, guild_id=test_guild, snapshot=_message(sb_post_id, author_id=author_bot, bot=True))
    await entries.upsert(nested)
    assert not await entries.delete_duplicate(nested.model_copy(update={'starboard_message_id': 999}))
    vote = await votes.get_active(msg_id, user_1)
    await votes.upsert_active(vote.model_copy(update={'message_id': sb_post_id, 'author_id': author_bot}))
    guild.ccboard.enabled = guild.starboard.enabled = False
    bot = MagicMock()
    bot.user.id = author_bot
    monkeypatch.setattr(duplicates, 'bot', bot)
    checkpoint = maintenance.Progress(operation='recover', state='interrupted', fingerprint='test', total=64, completed=25, stats={})
    await maintenance._save(test_guild, checkpoint)
    report = await auditor.duplicate_report(guild, author_bot)
    result = await duplicates.remove_duplicates(guild, report['revision'])
    assert result == {'unposted': 1, 'deleted': 0, 'missing': 0, 'skipped': []}
    bot.get_channel.assert_not_called()
    assert await entries.get_by_starboard_message(sb_post_id) == original
    assert await entries.get(sb_post_id) is None
    assert await votes.get_active(msg_id, user_1) == vote
    assert await votes.get_active(sb_post_id, user_1) is None
    assert (await votes.list_for_message(sb_post_id))[0].removed
    assert (await maintenance.status(test_guild)) == checkpoint.report()
    with pytest.raises(ConversionBlockedError, match='report changed'):
        await duplicates.remove_duplicates(guild, report['revision'])
