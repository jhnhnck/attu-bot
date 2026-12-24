# SPDX-License-Identifier: Apache-2.0
"""tests.python.unit.test_ccboard_watcher | unit tests for the ccboard reaction watcher."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from attu_models import MessageAuthor, MessageContent, MessageDocument, MessageRefs
from nova_core import ccboard
from nova_core.ccboard import watcher
from nova_core.ccboard.documents import BoardEntryDocument, ReactionDocument
from nova_core.config import GuildCCBoard
from tests.conftest import test_guild


# --- constants ---

channel_id = 5555555555
ccboard_channel_id = 9999999999
message_id = 111000111000111000
author_id = 573360359566737409
user_id = 100000001
reactor_id = 100000002

emoji_star = '⭐'
emoji_fire = '🔥'
emoji_skull = '💀'


# --- fixtures ---


@pytest.fixture
def cfg():
    """default ccboard config with star=+1, fire=+2, skull=-1"""
    return GuildCCBoard(
        enabled=True,
        channel_id=ccboard_channel_id,
        emojis={emoji_star: 1, emoji_fire: 2, emoji_skull: -1},
        super_bonus=1,
        threshold=2,
        points_label='stars',
    )


@pytest.fixture
def make_guild_ccboard(make_guild, cfg):
    """install a guild config with the ccboard test cfg attached"""
    gc = make_guild()
    gc.ccboard = cfg
    return gc


@pytest.fixture
def snapshot():
    """default MessageDocument snapshot for a non-bot user message"""
    return MessageDocument(
        message_id=message_id,
        guild_id=test_guild,
        channel_id=channel_id,
        author=MessageAuthor(id=author_id, name='AuthorUser', bot=False),
        content=MessageContent(text='hello world'),
        refs=MessageRefs(),
        created_at=1704067200,
    )


@pytest.fixture
def entry_doc(snapshot):
    """BoardEntryDocument for the standard snapshot"""
    return BoardEntryDocument(
        message_id=message_id,
        channel_id=channel_id,
        guild_id=test_guild,
        author_id=author_id,
        snapshot=snapshot,
    )


@pytest.fixture
def reaction_repo():
    """AsyncMock-backed ReactionRepository drop-in"""
    repo = MagicMock()
    repo.get_active = AsyncMock(return_value=None)
    repo.upsert_active = AsyncMock(return_value=None)
    repo.soft_delete = AsyncMock(return_value=None)
    repo.soft_delete_all_for_message = AsyncMock(return_value=0)
    repo.aggregate_points = AsyncMock(return_value=(0, 0))
    return repo


@pytest.fixture
def entry_repo(entry_doc):
    """AsyncMock-backed EntryRepository drop-in; pre-populated with entry_doc"""
    repo = MagicMock()
    repo.get = AsyncMock(return_value=entry_doc)
    repo.get_by_starboard_message = AsyncMock(return_value=None)
    repo.get_by_display_message = AsyncMock(return_value=None)
    repo.upsert = AsyncMock(return_value=None)
    repo.set_points = AsyncMock(return_value=None)
    repo.mark_dirty = AsyncMock(return_value=None)
    return repo


@pytest.fixture(autouse=True)
def _wire_repos(reaction_repo, entry_repo, monkeypatch):
    """install AsyncMock repos onto ccboard module for the duration of a test"""
    monkeypatch.setattr(ccboard, '_reaction_repo', reaction_repo)
    monkeypatch.setattr(ccboard, '_entry_repo', entry_repo)
    yield
    # ensure pending-removal state never bleeds across tests
    ccboard._pending_bot_removals.clear()
    ccboard._locks.clear()


@pytest.fixture(autouse=True)
def _stub_remove_reaction(monkeypatch):
    """default: discord remove succeeds. tests override via the returned stub."""
    stub = AsyncMock(return_value=True)
    monkeypatch.setattr(watcher, '_remove_reaction_from_discord', stub)
    return stub


# --- tests ---


@pytest.mark.asyncio
async def test_self_star_echo_ignored(make_guild_ccboard, entry_doc, reaction_repo):
    """case 1: self-star registers a pending key, removes via discord, then a remove echo
    consumes the key and leaves the (absent) ReactionDocument untouched."""
    # author reacts to their own message - this is a self-star
    await watcher.handle_reaction_add(
        guild_id=test_guild,
        channel_id=channel_id,
        message_id=message_id,
        user_id=author_id,
        emoji_str=emoji_star,
        is_burst=False,
        is_bot=False,
    )

    # pending key registered for the *physical* discord location
    assert (channel_id, message_id, author_id, emoji_star) in ccboard._pending_bot_removals
    # no ReactionDocument was upserted for the self-star
    reaction_repo.upsert_active.assert_not_called()

    # echo from discord arrives - same physical location
    await watcher.handle_reaction_remove(
        guild_id=test_guild,
        channel_id=channel_id,
        message_id=message_id,
        user_id=author_id,
        emoji_str=emoji_star,
    )

    # echo consumed the key; nothing was soft-deleted
    assert (channel_id, message_id, author_id, emoji_star) not in ccboard._pending_bot_removals
    reaction_repo.soft_delete.assert_not_called()


@pytest.mark.asyncio
async def test_vote_change_echo_ignored(make_guild_ccboard, entry_doc, reaction_repo, _stub_remove_reaction):
    """case 2: user has active star vote; adding fire removes the old star from discord
    via source_message_id/source_channel_id and registers the pending key. the echo
    consumes the key, the old doc is soft-deleted, and the new fire doc is created."""
    old_source_channel = ccboard_channel_id
    old_source_message = 222000222000222000  # the user originally reacted on the starboard post
    existing = ReactionDocument(
        message_id=message_id,
        user_id=reactor_id,
        guild_id=test_guild,
        author_id=author_id,
        emoji_str=emoji_star,
        is_super=False,
        point_value=1,
        reacted_at=1,
        removed=False,
        removed_at=None,
        source_message_id=old_source_message,
        source_channel_id=old_source_channel,
    )
    reaction_repo.get_active.return_value = existing

    await watcher.handle_reaction_add(
        guild_id=test_guild,
        channel_id=channel_id,
        message_id=message_id,
        user_id=reactor_id,
        emoji_str=emoji_fire,
        is_burst=False,
        is_bot=False,
    )

    # discord removal targeted the OLD physical location, not the new one
    _stub_remove_reaction.assert_awaited_once_with(old_source_channel, old_source_message, reactor_id, emoji_star)
    # old doc soft-deleted with expected_emoji=star
    reaction_repo.soft_delete.assert_awaited_once()
    sd_call = reaction_repo.soft_delete.call_args
    assert sd_call.kwargs.get('expected_emoji') == emoji_star
    # new fire doc upserted
    reaction_repo.upsert_active.assert_awaited()
    upserted = reaction_repo.upsert_active.call_args.args[0]
    assert upserted.emoji_str == emoji_fire
    assert upserted.point_value == 2

    # the pending key was registered then consumed by the discord removal echo path -
    # since _stub_remove_reaction returned True, the key remains pending for the echo
    assert (old_source_channel, old_source_message, reactor_id, emoji_star) in ccboard._pending_bot_removals

    # simulate the echoed remove event
    await watcher.handle_reaction_remove(
        guild_id=test_guild,
        channel_id=old_source_channel,
        message_id=old_source_message,
        user_id=reactor_id,
        emoji_str=emoji_star,
    )

    # echo consumed; soft_delete not called a second time
    assert (old_source_channel, old_source_message, reactor_id, emoji_star) not in ccboard._pending_bot_removals
    assert reaction_repo.soft_delete.await_count == 1


@pytest.mark.asyncio
async def test_same_emoji_re_react_phantom_recovery(make_guild_ccboard, entry_doc, reaction_repo, _stub_remove_reaction):
    """case 3: user has an active star and re-reacts with star (a missed remove left the
    db inconsistent with discord). refresh in place; no discord removal; no pending key."""
    existing = ReactionDocument(
        message_id=message_id,
        user_id=reactor_id,
        guild_id=test_guild,
        author_id=author_id,
        emoji_str=emoji_star,
        is_super=False,
        point_value=1,
        reacted_at=1,
        removed=False,
        removed_at=None,
        source_message_id=message_id,
        source_channel_id=channel_id,
    )
    reaction_repo.get_active.return_value = existing

    await watcher.handle_reaction_add(
        guild_id=test_guild,
        channel_id=channel_id,
        message_id=message_id,
        user_id=reactor_id,
        emoji_str=emoji_star,
        is_burst=False,
        is_bot=False,
    )

    # no discord removal, no pending key
    _stub_remove_reaction.assert_not_called()
    assert len(ccboard._pending_bot_removals) == 0
    # no soft_delete - this was a refresh, not a vote change
    reaction_repo.soft_delete.assert_not_called()
    # the existing record is refreshed in place via upsert_active
    reaction_repo.upsert_active.assert_awaited_once()
    refreshed = reaction_repo.upsert_active.call_args.args[0]
    assert refreshed.emoji_str == emoji_star
    assert refreshed.user_id == reactor_id
    # stamp last_recounted_at so the auditor's staleness predicate sees this as fresh
    assert refreshed.last_recounted_at is not None
    assert refreshed.last_recounted_at == refreshed.reacted_at


@pytest.mark.asyncio
async def test_same_emoji_refresh_re_snapshots_point_value_after_weight_change(make_guild_ccboard, cfg, entry_doc, reaction_repo, _stub_remove_reaction):
    """when cfg weights changed after the original reaction, the same-emoji
    refresh path re-snapshots point_value from current cfg and stamps last_recounted_at
    so the auditor's staleness predicate skips this record on the next recount pass."""
    existing = ReactionDocument(
        message_id=message_id,
        user_id=reactor_id,
        guild_id=test_guild,
        author_id=author_id,
        emoji_str=emoji_star,
        is_super=False,
        point_value=1,  # snapshot from before the weight bump
        reacted_at=1,
        removed=False,
        removed_at=None,
        source_message_id=message_id,
        source_channel_id=channel_id,
        last_recounted_at=None,
    )
    reaction_repo.get_active.return_value = existing
    cfg.emojis[emoji_star] = 7  # admin bumped the weight via the web UI

    await watcher.handle_reaction_add(
        guild_id=test_guild,
        channel_id=channel_id,
        message_id=message_id,
        user_id=reactor_id,
        emoji_str=emoji_star,
        is_burst=False,
        is_bot=False,
    )

    refreshed = reaction_repo.upsert_active.call_args.args[0]
    assert refreshed.point_value == 7
    assert refreshed.last_recounted_at is not None


@pytest.mark.asyncio
async def test_vote_change_removal_failure(make_guild_ccboard, entry_doc, reaction_repo, _stub_remove_reaction):
    """case 4: discord remove_reaction raises during vote change. pending key is
    discarded, old doc still soft-deleted, new doc still created - db correctness wins."""
    _stub_remove_reaction.return_value = False  # simulates a 404/429/network error

    existing = ReactionDocument(
        message_id=message_id,
        user_id=reactor_id,
        guild_id=test_guild,
        author_id=author_id,
        emoji_str=emoji_star,
        is_super=False,
        point_value=1,
        reacted_at=1,
        removed=False,
        removed_at=None,
        source_message_id=message_id,
        source_channel_id=channel_id,
    )
    reaction_repo.get_active.return_value = existing

    await watcher.handle_reaction_add(
        guild_id=test_guild,
        channel_id=channel_id,
        message_id=message_id,
        user_id=reactor_id,
        emoji_str=emoji_fire,
        is_burst=False,
        is_bot=False,
    )

    # pending key was registered then discarded after the failed remove
    assert (channel_id, message_id, reactor_id, emoji_star) not in ccboard._pending_bot_removals
    # old doc still soft-deleted; new fire doc still upserted
    reaction_repo.soft_delete.assert_awaited_once()
    reaction_repo.upsert_active.assert_awaited()
    new_doc = reaction_repo.upsert_active.call_args.args[0]
    assert new_doc.emoji_str == emoji_fire


@pytest.mark.asyncio
async def test_user_initiated_removal_processed(make_guild_ccboard, entry_doc, reaction_repo):
    """case 5: a real user-initiated remove with no pending key flows through to
    soft_delete after redirect resolution."""
    existing = ReactionDocument(
        message_id=message_id,
        user_id=reactor_id,
        guild_id=test_guild,
        author_id=author_id,
        emoji_str=emoji_star,
        is_super=False,
        point_value=1,
        reacted_at=1,
        removed=False,
        removed_at=None,
        source_message_id=message_id,
        source_channel_id=channel_id,
    )
    reaction_repo.get_active.return_value = existing
    reaction_repo.soft_delete.return_value = existing

    await watcher.handle_reaction_remove(
        guild_id=test_guild,
        channel_id=channel_id,
        message_id=message_id,
        user_id=reactor_id,
        emoji_str=emoji_star,
    )

    reaction_repo.soft_delete.assert_awaited_once()
    sd_call = reaction_repo.soft_delete.call_args
    assert sd_call.kwargs.get('expected_emoji') == emoji_star


@pytest.mark.asyncio
async def test_pending_key_discarded_on_self_star_api_failure(make_guild_ccboard, entry_doc, _stub_remove_reaction):
    """case 6: self-star removal hits an api error; pending key must be discarded
    so a stale entry doesn't suppress a future remove event."""
    _stub_remove_reaction.return_value = False

    await watcher.handle_reaction_add(
        guild_id=test_guild,
        channel_id=channel_id,
        message_id=message_id,
        user_id=author_id,
        emoji_str=emoji_star,
        is_burst=False,
        is_bot=False,
    )

    # the pending key was registered before the api call and discarded after failure
    assert (channel_id, message_id, author_id, emoji_star) not in ccboard._pending_bot_removals


@pytest.mark.asyncio
async def test_stale_echo_rejected_by_emoji_mismatch(make_guild_ccboard, entry_doc, reaction_repo):
    """case 7: user has active fire; a stale star remove arrives. doc.emoji_str != incoming;
    the watcher ignores the remove rather than soft-deleting the wrong record."""
    existing = ReactionDocument(
        message_id=message_id,
        user_id=reactor_id,
        guild_id=test_guild,
        author_id=author_id,
        emoji_str=emoji_fire,
        is_super=False,
        point_value=2,
        reacted_at=1,
        removed=False,
        removed_at=None,
        source_message_id=message_id,
        source_channel_id=channel_id,
    )
    reaction_repo.get_active.return_value = existing

    await watcher.handle_reaction_remove(
        guild_id=test_guild,
        channel_id=channel_id,
        message_id=message_id,
        user_id=reactor_id,
        emoji_str=emoji_star,
    )

    # mismatched emoji - ignored entirely
    reaction_repo.soft_delete.assert_not_called()


# --- mock-compensation test ---


def test_extension_imports_cleanly_with_ccboard_wiring():
    """compensation: ccboard is now manifest-driven; events.py must contain no ccboard
    registrations; the manifest must export the expected structure.
    """
    import importlib

    events_mod = importlib.import_module('nova_core.client.events')
    # ccboard is loaded by the FeatureManifest loader, not events.py
    assert not hasattr(events_mod, '_ccboard_enabled')
    ccboard_mod = importlib.import_module('nova_core.ccboard')
    from nova_core.manifest import FeatureManifest

    assert isinstance(ccboard_mod.manifest, FeatureManifest)
    # watcher must still be directly importable
    importlib.import_module('nova_core.ccboard.watcher')


# --- starboard mock-compensation and _starboard_enabled unit tests ---


def test_extension_imports_cleanly_with_starboard_wiring():
    """compensation: starboard is now manifest-driven; events.py must contain no starboard
    registrations; the manifest must export the expected structure.
    """
    import importlib

    events_mod = importlib.import_module('nova_core.client.events')
    # starboard is loaded by the FeatureManifest loader, not events.py
    assert not hasattr(events_mod, '_starboard_enabled')
    starboard_mod = importlib.import_module('nova_core.starboard')
    from nova_core.manifest import FeatureManifest

    assert isinstance(starboard_mod.manifest, FeatureManifest)
    # handlers must still be directly importable
    importlib.import_module('nova_core.starboard.handlers')


def test_starboard_enabled_returns_false_when_config_disabled(monkeypatch):
    """_starboard_enabled returns False when guild config has starboard.enabled=False"""
    import importlib
    from unittest.mock import MagicMock

    starboard_mod = importlib.import_module('nova_core.starboard')

    mock_starboard = MagicMock()
    mock_starboard.enabled = False
    mock_guild = MagicMock()
    mock_guild.starboard = mock_starboard
    mock_config = MagicMock()
    mock_config.guild.return_value = mock_guild

    # _starboard_enabled does a local import of config; patch the module it uses
    import nova_core.client.core as core_mod

    monkeypatch.setattr(core_mod, 'config', mock_config)
    assert starboard_mod._starboard_enabled(12345) is False


def test_starboard_enabled_returns_true_on_config_exception(monkeypatch):
    """_starboard_enabled fails open - returns True when config.guild() raises so a
    config error never silently suppresses starboard reactions"""
    import importlib
    from unittest.mock import MagicMock

    starboard_mod = importlib.import_module('nova_core.starboard')

    mock_config = MagicMock()
    mock_config.guild.side_effect = Exception('config not loaded')

    import nova_core.client.core as core_mod

    monkeypatch.setattr(core_mod, 'config', mock_config)
    assert starboard_mod._starboard_enabled(12345) is True


@pytest.mark.parametrize(('channel', 'target'), [(channel_id, message_id), (ccboard_channel_id, message_id + 1)])
async def test_excluded_reactions_do_not_recreate_entries(make_guild_ccboard, entry_repo, reaction_repo, channel, target):
    make_guild_ccboard.ccboard.migration_exclusions = {str(message_id): str(message_id + 1)}
    await watcher.handle_reaction_add(test_guild, channel, target, reactor_id, emoji_star, False, False)
    entry_repo.get.assert_not_awaited()
    reaction_repo.upsert_active.assert_not_awaited()


@pytest.mark.asyncio
async def test_reviewed_standalone_bot_skips_reply_lookup(cfg, snapshot, entry_repo, monkeypatch):
    cfg.standalone_bot_posts = [str(message_id)]
    snapshot.author.bot = True
    snapshot.refs.reply_to = message_id + 1
    entry_repo.get.return_value = None
    reply = AsyncMock()
    monkeypatch.setattr(watcher, '_resolve_snapshot', AsyncMock(return_value=snapshot))
    monkeypatch.setattr(watcher, '_resolve_reply_snapshot', reply)
    monkeypatch.setattr(watcher, '_backfill_existing_reactions', AsyncMock())
    entry = await watcher._ensure_entry(real_message_id=message_id, real_channel_id=channel_id, guild_id=test_guild, cfg=cfg, skip_user=0, skip_emoji='', now=1704067200)
    reply.assert_not_awaited()
    assert entry.snapshot.author.bot
    assert entry.effective_author_id is None
    entry_repo.upsert.assert_awaited_once_with(entry)


@pytest.mark.asyncio
@pytest.mark.parametrize(('weight', 'points'), [(5, 6), (2, 3), (-2, -3), (0, 0)])
async def test_super_reaction_follows_weight_direction(make_guild_ccboard, reaction_repo, weight, points):
    make_guild_ccboard.ccboard.emojis[emoji_star] = weight
    await watcher.handle_reaction_add(test_guild, channel_id, message_id, reactor_id, emoji_star, True, False)
    assert reaction_repo.upsert_active.await_args.args[0].point_value == points


async def test_forward_skips_legacy_reply_reference(snapshot, monkeypatch):
    snapshot.content.forwarded = True
    snapshot.refs.reply_to = message_id + 1
    repo = MagicMock()
    monkeypatch.setattr(watcher, '_get_message_repo', lambda: repo)
    assert await watcher._resolve_reply_snapshot(snapshot, test_guild) is None
    repo.get.assert_not_called()


@pytest.mark.parametrize('display', [True, False])
async def test_track_reply_quotes_board_original_without_redirecting_credit(cfg, snapshot, entry_doc, entry_repo, monkeypatch, display):
    wrapper = snapshot.model_copy(deep=True)
    wrapper.message_id = message_id + 1
    wrapper.author.bot = True
    wrapper.author.id = reactor_id
    response = snapshot.model_copy(deep=True)
    response.message_id = message_id + 2
    response.author.bot = True
    response.refs.reply_to = wrapper.message_id
    entry_repo.get.return_value = None
    lookup = entry_repo.get_by_display_message if display else entry_repo.get_by_starboard_message
    lookup.return_value = entry_doc
    monkeypatch.setattr(watcher, '_resolve_snapshot', AsyncMock(return_value=response))
    monkeypatch.setattr(watcher, '_resolve_reply_snapshot', AsyncMock(return_value=wrapper))
    monkeypatch.setattr(watcher, '_backfill_existing_reactions', AsyncMock())
    entry = await watcher._ensure_entry(real_message_id=response.message_id, real_channel_id=channel_id, guild_id=test_guild, cfg=cfg, skip_user=0, skip_emoji='', now=1704067200)
    lookup.assert_awaited_once_with(wrapper.message_id)
    assert entry.reply_snapshot == snapshot
    assert entry.effective_author_id == wrapper.author.id
    assert entry.snapshot == response


async def test_board_quote_rejects_cross_guild_and_self_references(snapshot, entry_repo, monkeypatch):
    wrapper = snapshot.model_copy(deep=True)
    wrapper.author.bot = True
    wrapper.message_id += 1
    snapshot.refs.reply_to = wrapper.message_id
    wrapper.refs.starboard_post = snapshot.message_id
    assert await watcher.board_reply_context(snapshot, wrapper) == wrapper
    foreign = snapshot.model_copy(deep=True)
    foreign.message_id += 2
    foreign.guild_id += 1
    wrapper.refs.starboard_post = foreign.message_id
    repo = MagicMock()
    repo.get = AsyncMock(return_value=foreign)
    monkeypatch.setattr(watcher, '_get_message_repo', lambda: repo)
    entry_repo.get.return_value = None
    assert await watcher.board_reply_context(snapshot, wrapper) == wrapper


@pytest.mark.parametrize(('votes', 'expected'), [({1: 2, 2: -3}, -3), ({1: 2, 2: -2}, 2), ({2: -3, 3: 3}, -3), ({3: 3, 2: -3}, -3), ({2: 6, 1: -2}, 6)])
def test_linked_vote_strength_and_ties(votes, expected):
    cfg = GuildCCBoard(account_links={'2': '1', '3': '1'})
    assert cfg.counted_votes(votes, 4) == {1: expected}
    assert cfg.counted_votes(votes, 2) == {}
    assert GuildCCBoard().counted_votes(votes, 4) == votes


async def test_linked_author_reaction_removed_from_actual_account(make_guild_ccboard, cfg, entry_doc, reaction_repo, monkeypatch):
    entry_doc.effective_author_id = user_id
    cfg.account_links = {str(reactor_id): str(user_id)}
    remove = AsyncMock()
    monkeypatch.setattr(watcher, '_safe_remove_reaction', remove)
    await watcher.handle_reaction_add(test_guild, channel_id, message_id, reactor_id, emoji_star, False, False)
    remove.assert_awaited_once_with(channel_id, message_id, reactor_id, emoji_star)
    reaction_repo.upsert_active.assert_not_awaited()


@pytest.mark.parametrize('score', ['30 points', '**-6 <:cc:123>**', '⭐ **3**'])
def test_only_recognize_own_same_guild_board_headers(score):
    content = f'{score} | https://discord.com/channels/{test_guild}/{channel_id}/{message_id}'
    assert watcher.board_header_target(content, test_guild, author_id, author_id) == (channel_id, message_id)
    assert watcher.board_header_target(content, test_guild + 1, author_id, author_id) is None
    assert watcher.board_header_target(content, test_guild, reactor_id, author_id) is None
    assert watcher.board_header_target(content.replace(score, 'ordinary post'), test_guild, author_id, author_id) is None


async def test_nested_post_sends_vote_to_original_and_keeps_physical_source(make_guild_ccboard, entry_doc, entry_repo, reaction_repo):
    nested = entry_doc.model_copy(deep=True)
    nested.snapshot.author.bot = True
    nested.channel_id = ccboard_channel_id
    nested.message_id = 101
    entry_repo.get_by_starboard_message.side_effect = {102: nested, 101: entry_doc}.get
    await watcher.handle_reaction_add(test_guild, ccboard_channel_id, 102, reactor_id, emoji_star, False, False)
    vote = reaction_repo.upsert_active.await_args.args[0]
    assert (vote.message_id, vote.source_message_id) == (message_id, 102)
    reaction_repo.get_active.return_value = vote
    await watcher.handle_reaction_remove(test_guild, ccboard_channel_id, 101, reactor_id, emoji_star)
    reaction_repo.soft_delete.assert_not_awaited()
    await watcher.handle_reaction_clear(test_guild, ccboard_channel_id, 102)
    assert reaction_repo.soft_delete_all_for_message.await_args.kwargs['source_message_id'] == 102
    await watcher.handle_reaction_clear_emoji(test_guild, ccboard_channel_id, 102, emoji_star)
    assert reaction_repo.soft_delete_all_for_message.await_args.kwargs['emoji_str'] == emoji_star


async def test_circular_and_foreign_redirects_do_not_mutate_votes(make_guild_ccboard, entry_doc, entry_repo, reaction_repo):
    entry_doc.snapshot.author.bot = True
    entry_doc.channel_id = ccboard_channel_id
    entry_repo.get_by_starboard_message.return_value = entry_doc
    await watcher.handle_reaction_clear(test_guild, ccboard_channel_id, message_id)
    entry_doc.guild_id += 1
    await watcher.handle_reaction_clear(test_guild, ccboard_channel_id, message_id)
    reaction_repo.soft_delete_all_for_message.assert_not_awaited()
