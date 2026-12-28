# SPDX-License-Identifier: Apache-2.0
"""tests.python.unit.test_ccboard_auditor | unit tests for the ccboard auditor task."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from attu_models import MessageAuthor, MessageContent, MessageDocument, MessageRefs
from nova_core import ccboard
from nova_core.ccboard import auditor as auditor_mod
from nova_core.ccboard import guards, maintenance
from nova_core.ccboard import watcher as watcher_mod
from nova_core.ccboard.auditor import (
    AuditorTask,
    PassResult,
    _compute_diff,
    _is_stale,
    _LiveReaction,
    auditor_task,
)
from nova_core.ccboard.documents import BoardEntryDocument, ReactionDocument
from nova_core.config import GuildCCBoard
from tests.conftest import test_guild


# --- constants ---

guild_id = test_guild
channel_id = 5555555555
ccboard_channel_id = 9999999999
message_id = 111000111000111000
author_id = 573360359566737409
reactor_a = 100000001
reactor_b = 100000002
bot_user_id = 100000099

emoji_star = '⭐'
emoji_fire = '🔥'
emoji_skull = '💀'


# --- fixtures ---


@pytest.fixture
def cfg():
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
    gc = make_guild()
    gc.ccboard = cfg
    return gc


@pytest.fixture
def snapshot():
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
    return BoardEntryDocument(
        message_id=message_id,
        channel_id=channel_id,
        guild_id=test_guild,
        author_id=author_id,
        snapshot=snapshot,
    )


@pytest.fixture
def reaction_repo():
    repo = MagicMock()
    repo.get_active = AsyncMock(return_value=None)
    repo.upsert_active = AsyncMock(return_value=None)
    repo.soft_delete = AsyncMock(return_value=None)
    repo.soft_delete_all_for_message = AsyncMock(return_value=0)
    repo.list_for_message = AsyncMock(return_value=[])
    repo.aggregate_points = AsyncMock(return_value=(3, 3))
    return repo


@pytest.fixture
def entry_repo(entry_doc):
    repo = MagicMock()
    repo.get = AsyncMock(return_value=entry_doc)
    repo.get_by_starboard_message = AsyncMock(return_value=None)
    repo.get_by_display_message = AsyncMock(return_value=None)
    repo.set_points = AsyncMock(return_value=None)
    repo.mark_dirty = AsyncMock(return_value=None)
    return repo


@pytest.fixture(autouse=True)
def _wire_repos(reaction_repo, entry_repo, monkeypatch):
    monkeypatch.setattr(ccboard, '_reaction_repo', reaction_repo)
    monkeypatch.setattr(ccboard, '_entry_repo', entry_repo)
    yield
    ccboard._pending_bot_removals.clear()
    ccboard._locks.clear()


@pytest.fixture
def stub_safe_remove(monkeypatch):
    """patch the watcher's _safe_remove_reaction so reconcile's apply path doesn't touch discord"""
    stub = AsyncMock(return_value=True)
    monkeypatch.setattr(watcher_mod, '_safe_remove_reaction', stub)
    return stub


def _live(user_id: int, emoji: str, *, is_super: bool = False, is_bot_reactor: bool = False) -> _LiveReaction:
    return _LiveReaction(user_id=user_id, emoji_str=emoji, is_super=is_super, is_bot_reactor=is_bot_reactor)


def _db_reaction(
    user_id: int,
    emoji: str,
    *,
    is_super: bool = False,
    point_value: int = 1,
    reacted_at: int = 1704067200,
    last_recounted_at: int | None = None,
) -> ReactionDocument:
    return ReactionDocument(
        message_id=message_id,
        user_id=user_id,
        guild_id=test_guild,
        author_id=author_id,
        emoji_str=emoji,
        is_super=is_super,
        point_value=point_value,
        reacted_at=reacted_at,
        source_message_id=message_id,
        source_channel_id=channel_id,
        last_recounted_at=last_recounted_at,
    )


# --- _compute_diff tests ---


class TestComputeDiff:
    def test_add_only(self):
        """user reacted live, nothing in db: counts as an add"""
        diff = _compute_diff(
            live_rows=[_live(reactor_a, emoji_star)],
            db_active={},
            credited_author_id=author_id,
            partial=False,
        )
        assert len(diff.to_add) == 1
        assert diff.to_add[0].user_id == reactor_a
        assert diff.to_replace == []
        assert diff.to_remove == []
        assert diff.matching_count == 0

    def test_remove_only_when_not_partial(self):
        """db has user, live is empty, partial=False: counts as a remove"""
        diff = _compute_diff(
            live_rows=[],
            db_active={reactor_a: _db_reaction(reactor_a, emoji_star)},
            credited_author_id=author_id,
            partial=False,
        )
        assert diff.to_add == []
        assert len(diff.to_remove) == 1
        assert diff.to_remove[0].user_id == reactor_a

    def test_partial_suppresses_remove(self):
        """db has user but live empty under partial=True: must not remove (could be pagination loss)"""
        diff = _compute_diff(
            live_rows=[],
            db_active={reactor_a: _db_reaction(reactor_a, emoji_star)},
            credited_author_id=author_id,
            partial=True,
        )
        assert diff.to_remove == []
        assert diff.to_add == []
        assert diff.matching_count == 0

    def test_replace_when_emoji_changes(self):
        diff = _compute_diff(
            live_rows=[_live(reactor_a, emoji_fire)],
            db_active={reactor_a: _db_reaction(reactor_a, emoji_star)},
            credited_author_id=author_id,
            partial=False,
        )
        assert diff.to_add == []
        assert diff.to_remove == []
        assert len(diff.to_replace) == 1
        live, db_row = diff.to_replace[0]
        assert live.emoji_str == emoji_fire
        assert db_row.emoji_str == emoji_star

    def test_replace_when_super_flag_flips(self):
        diff = _compute_diff(
            live_rows=[_live(reactor_a, emoji_star, is_super=True)],
            db_active={reactor_a: _db_reaction(reactor_a, emoji_star, is_super=False)},
            credited_author_id=author_id,
            partial=False,
        )
        assert len(diff.to_replace) == 1
        assert diff.matching_count == 0

    def test_matching(self):
        """same user, same emoji, same super flag: counted as matching, not added or replaced"""
        diff = _compute_diff(
            live_rows=[_live(reactor_a, emoji_star)],
            db_active={reactor_a: _db_reaction(reactor_a, emoji_star)},
            credited_author_id=author_id,
            partial=False,
        )
        assert diff.to_add == []
        assert diff.to_replace == []
        assert diff.to_remove == []
        assert diff.matching_count == 1

    def test_strip_self_reaction(self):
        """author reacting to their own message gets stripped, not added or replaced"""
        diff = _compute_diff(
            live_rows=[_live(author_id, emoji_star)],
            db_active={},
            credited_author_id=author_id,
            partial=False,
        )
        assert diff.to_add == []
        assert len(diff.to_strip_from_discord) == 1
        assert diff.to_strip_from_discord[0].user_id == author_id

    def test_strip_bot_reaction(self):
        """bot reactors get stripped from discord, never added"""
        diff = _compute_diff(
            live_rows=[_live(bot_user_id, emoji_star, is_bot_reactor=True)],
            db_active={},
            credited_author_id=author_id,
            partial=False,
        )
        assert diff.to_add == []
        assert len(diff.to_strip_from_discord) == 1
        assert diff.to_strip_from_discord[0].is_bot_reactor is True

    def test_strip_extras_one_vote(self):
        """same user with two emojis: first is added, second goes to strip_extras"""
        diff = _compute_diff(
            live_rows=[
                _live(reactor_a, emoji_star),
                _live(reactor_a, emoji_fire),
            ],
            db_active={},
            credited_author_id=author_id,
            partial=False,
        )
        assert len(diff.to_add) == 1
        assert diff.to_add[0].emoji_str == emoji_star
        assert len(diff.to_strip_extras) == 1
        assert diff.to_strip_extras[0].emoji_str == emoji_fire

    def test_recount_when_match_is_stale(self):
        """matching record whose effective freshness predates weights_updated_at moves to to_recount"""
        stale = _db_reaction(reactor_a, emoji_star, reacted_at=100, last_recounted_at=None)
        diff = _compute_diff(
            live_rows=[_live(reactor_a, emoji_star)],
            db_active={reactor_a: stale},
            credited_author_id=author_id,
            partial=False,
            weights_updated_at=200,
        )
        assert diff.matching_count == 0
        assert len(diff.to_recount) == 1
        assert diff.to_recount[0] is stale

    def test_recount_skipped_when_last_recounted_after_bump(self):
        """last_recounted_at >= weights_updated_at keeps the record in matching_count"""
        fresh = _db_reaction(reactor_a, emoji_star, reacted_at=50, last_recounted_at=300)
        diff = _compute_diff(
            live_rows=[_live(reactor_a, emoji_star)],
            db_active={reactor_a: fresh},
            credited_author_id=author_id,
            partial=False,
            weights_updated_at=200,
        )
        assert diff.matching_count == 1
        assert diff.to_recount == []

    def test_recount_zero_weights_updated_at_short_circuits(self):
        """weights_updated_at == 0 keeps every match counted; no recount work done"""
        old = _db_reaction(reactor_a, emoji_star, reacted_at=10, last_recounted_at=None)
        diff = _compute_diff(
            live_rows=[_live(reactor_a, emoji_star)],
            db_active={reactor_a: old},
            credited_author_id=author_id,
            partial=False,
            weights_updated_at=0,
        )
        assert diff.matching_count == 1
        assert diff.to_recount == []

    def test_recount_does_not_fire_for_replace(self):
        """a record being replaced (different emoji) skips the recount path; replace already snapshots fresh point_value"""
        stale = _db_reaction(reactor_a, emoji_star, reacted_at=100, last_recounted_at=None)
        diff = _compute_diff(
            live_rows=[_live(reactor_a, emoji_fire)],
            db_active={reactor_a: stale},
            credited_author_id=author_id,
            partial=False,
            weights_updated_at=200,
        )
        assert len(diff.to_replace) == 1
        assert diff.to_recount == []


class TestIsStale:
    def test_zero_updated_at_means_never_stale(self):
        rec = _db_reaction(reactor_a, emoji_star, reacted_at=10, last_recounted_at=None)
        assert _is_stale(rec, weights_updated_at=0) is False

    def test_negative_updated_at_treated_as_zero(self):
        rec = _db_reaction(reactor_a, emoji_star, reacted_at=10, last_recounted_at=None)
        assert _is_stale(rec, weights_updated_at=-5) is False

    def test_falls_back_to_reacted_at_when_no_recount(self):
        rec = _db_reaction(reactor_a, emoji_star, reacted_at=100, last_recounted_at=None)
        assert _is_stale(rec, weights_updated_at=200) is True
        assert _is_stale(rec, weights_updated_at=99) is False

    def test_uses_last_recounted_at_when_set(self):
        """last_recounted_at overrides reacted_at - newer recount means fresh even if reacted_at is old"""
        rec = _db_reaction(reactor_a, emoji_star, reacted_at=10, last_recounted_at=300)
        assert _is_stale(rec, weights_updated_at=200) is False

    def test_equal_timestamp_is_fresh(self):
        """strict less-than: a record stamped at exactly weights_updated_at is considered fresh"""
        rec = _db_reaction(reactor_a, emoji_star, reacted_at=10, last_recounted_at=200)
        assert _is_stale(rec, weights_updated_at=200) is False


# --- reconcile_entry tests ---


@pytest.fixture
def task():
    return AuditorTask()


@pytest.fixture
def fake_discord_msg():
    """build a mock discord.Message with a configurable .reactions list.

    .users() returns an async iterator (the watcher path uses `async for`).
    """

    def _make(reactions: list[tuple[str, list, bool]]):
        msg = MagicMock()
        msg.id = message_id

        async def _empty_iter():
            return
            yield  # pragma: no cover - never reached, marks this as an async generator

        msg_reactions = []
        for emoji_str, users, is_burst in reactions:
            r = MagicMock()
            r.emoji = emoji_str
            r.count_details = MagicMock(normal=0 if is_burst else len(users), burst=len(users) if is_burst else 0)

            async def _users_iter(_users=users):
                for u in _users:
                    yield u

            r.users = MagicMock(side_effect=lambda _users=users, **_kwargs: _users_iter(_users))
            msg_reactions.append(r)
        msg.reactions = msg_reactions
        return msg

    return _make


def _user(user_id: int, *, bot: bool = False) -> MagicMock:
    u = MagicMock()
    u.id = user_id
    u.bot = bot
    return u


@pytest.fixture
def patch_fetch_message(monkeypatch, entry_repo, public_channels):
    """isolate source access here. component tests exercise ownership and guild checks."""
    from nova_core.ccboard import inventory

    client = MagicMock(user=MagicMock(id=bot_user_id))
    client.get_guild.return_value.me.guild.id = guild_id
    monkeypatch.setattr(auditor_mod, '_get_bot', lambda: client)
    monkeypatch.setattr(inventory, 'bot', client)
    monkeypatch.setattr(inventory, 'visible', lambda *_: True)
    monkeypatch.setattr(inventory.intake, 'allows_message', lambda *_: True)
    entry_repo.conflicting_sources = AsyncMock(return_value=set())

    def _install(message):
        if message is not None:
            message.author.id = author_id
            message.channel.id = channel_id
            message.content = 'original'
        monkeypatch.setattr(inventory, '_read', AsyncMock(return_value=message, side_effect=inventory.SourceError if message is None else None))

    return _install


class TestReconcileEntry:
    @pytest.mark.asyncio
    async def test_repos_not_initialized(self, task, monkeypatch):
        monkeypatch.setattr(ccboard, '_entry_repo', None)
        monkeypatch.setattr(ccboard, '_reaction_repo', None)

        result = await task.reconcile_entry(guild_id, message_id)
        assert isinstance(result, PassResult)
        assert result.mutated is False
        assert 'repos not initialized' in result.summary

    @pytest.mark.asyncio
    async def test_disabled_config(self, task, make_guild_ccboard):
        make_guild_ccboard.ccboard.enabled = False

        result = await task.reconcile_entry(guild_id, message_id)
        assert result.mutated is False
        assert 'disabled' in result.summary

    @pytest.mark.asyncio
    async def test_no_emojis_configured(self, task, make_guild_ccboard):
        make_guild_ccboard.ccboard.emojis = {}

        result = await task.reconcile_entry(guild_id, message_id)
        assert result.mutated is False
        assert 'emojis is empty' in result.summary

    @pytest.mark.asyncio
    async def test_missing_entry(self, task, make_guild_ccboard, entry_repo):
        entry_repo.get = AsyncMock(return_value=None)

        result = await task.reconcile_entry(guild_id, message_id)
        assert result.mutated is False
        assert 'no ccboard entry' in result.summary

    @pytest.mark.asyncio
    async def test_unfetchable_discord_message(self, task, make_guild_ccboard, patch_fetch_message):
        patch_fetch_message(None)

        result = await task.reconcile_entry(guild_id, message_id)
        assert result.mutated is False
        assert 'unavailable' in result.summary

    @pytest.mark.asyncio
    async def test_dry_run_summary_with_pending_diff(self, task, make_guild_ccboard, fake_discord_msg, patch_fetch_message, reaction_repo):
        """live has reactor_a/star, db empty: dry-run should report add=1 and not mutate"""
        patch_fetch_message(fake_discord_msg([(emoji_star, [_user(reactor_a)], False)]))
        reaction_repo.list_for_message = AsyncMock(return_value=[])

        result = await task.reconcile_entry(guild_id, message_id, dry_run=True)
        assert result.dry_run is True
        assert result.mutated is False
        assert 'add=1' in result.summary
        assert 'dry_run' in result.summary
        reaction_repo.upsert_active.assert_not_called()
        reaction_repo.soft_delete.assert_not_called()

    @pytest.mark.asyncio
    async def test_confirmed_check_preserves_mode_when_diff_empty(self, entry_doc, task, make_guild_ccboard, fake_discord_msg, patch_fetch_message, reaction_repo):
        """matching votes and totals leave routine checks clean."""
        entry_doc.net_points = entry_doc.positive_points = 1
        patch_fetch_message(fake_discord_msg([(emoji_star, [_user(reactor_a)], False)]))
        reaction_repo.list_for_message = AsyncMock(return_value=[_db_reaction(reactor_a, emoji_star)])

        result = await task.reconcile_entry(guild_id, message_id, dry_run=False)
        assert result.dry_run is False
        assert 'unchanged' in result.summary
        assert 'dry_run' not in result.summary
        assert result.mutated is False
        reaction_repo.upsert_active.assert_not_called()

    @pytest.mark.asyncio
    async def test_apply_path_writes_and_marks_dirty(self, task, make_guild_ccboard, fake_discord_msg, patch_fetch_message, reaction_repo, entry_repo, stub_safe_remove):
        """dry_run=False with a real diff: upserts the new reaction, recomputes points, marks dirty"""
        patch_fetch_message(fake_discord_msg([(emoji_star, [_user(reactor_a)], False)]))
        reaction_repo.list_for_message = AsyncMock(return_value=[])
        reaction_repo.aggregate_points = AsyncMock(return_value=(1, 1))

        result = await task.reconcile_entry(guild_id, message_id, dry_run=False)
        assert result.dry_run is False
        assert result.mutated is True
        assert 'APPLIED' in result.summary
        reaction_repo.upsert_active.assert_awaited_once()
        entry_repo.set_points.assert_awaited_once_with(message_id, net_points=1, positive_points=1, linked_score=False, queue_edit=False)

    @pytest.mark.asyncio
    async def test_apply_path_ignores_bot_without_discord_removal(self, task, make_guild_ccboard, fake_discord_msg, patch_fetch_message, reaction_repo, stub_safe_remove):
        """reconciliation never strips live reactions"""
        patch_fetch_message(fake_discord_msg([(emoji_star, [_user(bot_user_id, bot=True)], False)]))
        reaction_repo.list_for_message = AsyncMock(return_value=[])
        reaction_repo.aggregate_points = AsyncMock(return_value=(0, 0))

        await task.reconcile_entry(guild_id, message_id, dry_run=False)
        stub_safe_remove.assert_not_awaited()
        # nothing valid was added, so no upsert
        reaction_repo.upsert_active.assert_not_called()

    @pytest.mark.asyncio
    async def test_dry_run_reports_recount_when_weights_updated(self, task, make_guild_ccboard, fake_discord_msg, patch_fetch_message, reaction_repo):
        """live and db match but the db record predates weights_updated_at: dry-run reports recount=1, no mutation"""
        make_guild_ccboard.ccboard.weights_updated_at = 9_999_999_999
        stale_db = _db_reaction(reactor_a, emoji_star, reacted_at=100, last_recounted_at=None)
        patch_fetch_message(fake_discord_msg([(emoji_star, [_user(reactor_a)], False)]))
        reaction_repo.list_for_message = AsyncMock(return_value=[stale_db])

        result = await task.reconcile_entry(guild_id, message_id, dry_run=True)
        assert result.dry_run is True
        assert result.mutated is False
        assert 'recount=1' in result.summary
        assert 'match=0' in result.summary
        reaction_repo.upsert_active.assert_not_called()

    @pytest.mark.asyncio
    async def test_apply_path_recounts_stale_match_with_fresh_point_value(self, task, make_guild_ccboard, fake_discord_msg, patch_fetch_message, reaction_repo, entry_repo, stub_safe_remove):
        """confirm=True with a stale match: soft-delete + upsert under same emoji with current cfg point_value, last_recounted_at stamped"""
        # bump star weight to 5; existing record has point_value 1 from before the bump
        make_guild_ccboard.ccboard.emojis[emoji_star] = 5
        make_guild_ccboard.ccboard.weights_updated_at = 9_999_999_999
        stale_db = _db_reaction(reactor_a, emoji_star, reacted_at=100, last_recounted_at=None, point_value=1)
        patch_fetch_message(fake_discord_msg([(emoji_star, [_user(reactor_a)], False)]))
        reaction_repo.list_for_message = AsyncMock(return_value=[stale_db])
        reaction_repo.aggregate_points = AsyncMock(return_value=(5, 5))

        result = await task.reconcile_entry(guild_id, message_id, dry_run=False)

        assert result.mutated is True
        assert 'APPLIED' in result.summary
        assert 'recount=1' in result.summary
        reaction_repo.soft_delete.assert_not_awaited()
        # upsert called once with the new point_value
        upserted: ReactionDocument = reaction_repo.upsert_active.await_args.args[0]
        assert upserted.user_id == reactor_a
        assert upserted.emoji_str == emoji_star
        assert upserted.point_value == 5  # cfg.emojis[emoji_star] (5) + super_bonus * 0
        assert upserted.last_recounted_at is not None
        assert upserted.reacted_at == 100  # original reaction time preserved
        entry_repo.set_points.assert_awaited_once_with(message_id, net_points=5, positive_points=5, linked_score=False, queue_edit=True)


class TestRecountEntryWrapper:
    """`recount_entry` is a thin wrapper around `reconcile_entry` that retags the kind."""

    @pytest.mark.asyncio
    async def test_returns_kind_recount_entry(self, task, make_guild_ccboard, fake_discord_msg, patch_fetch_message, reaction_repo):
        patch_fetch_message(fake_discord_msg([(emoji_star, [_user(reactor_a)], False)]))
        reaction_repo.list_for_message = AsyncMock(return_value=[])

        result = await task.recount_entry(guild_id, message_id, dry_run=True)
        assert result.kind == 'recount_entry'
        assert result.dry_run is True
        assert result.mutated is False

    @pytest.mark.asyncio
    async def test_propagates_apply_path_through_to_reconcile(self, task, make_guild_ccboard, fake_discord_msg, patch_fetch_message, reaction_repo, entry_repo, stub_safe_remove):
        """confirm=True via recount_entry should mutate identically to reconcile_entry"""
        make_guild_ccboard.ccboard.weights_updated_at = 9_999_999_999
        stale_db = _db_reaction(reactor_a, emoji_star, reacted_at=100, last_recounted_at=None, point_value=1)
        patch_fetch_message(fake_discord_msg([(emoji_star, [_user(reactor_a)], False)]))
        reaction_repo.list_for_message = AsyncMock(return_value=[stale_db])
        reaction_repo.aggregate_points = AsyncMock(return_value=(1, 1))

        result = await task.recount_entry(guild_id, message_id, dry_run=False)
        assert result.kind == 'recount_entry'
        assert result.mutated is True
        assert 'recount=1' in result.summary
        reaction_repo.upsert_active.assert_awaited_once()


# --- singleton / scheduler-wiring guards ---


def test_singleton_is_audit_task():
    assert isinstance(auditor_task, AuditorTask)


def test_auditor_is_available_without_scheduling_a_loop():
    assert auditor_task not in ccboard.manifest.tasks
    assert all(task.name != 'CCBoardAuditor' for task in ccboard.manifest.tasks)


# --- reconcile_guild tests ---


def _make_entry(msg_id: int) -> MagicMock:
    e = MagicMock()
    e.message_id = msg_id
    return e


class TestReconcileGuild:
    @pytest.mark.asyncio
    async def test_repos_not_initialized(self, task, monkeypatch):
        monkeypatch.setattr(ccboard, '_entry_repo', None)
        monkeypatch.setattr(ccboard, '_reaction_repo', None)
        result = await task.reconcile_guild(guild_id)
        assert result.kind == 'reconcile_guild'
        assert result.mutated is False
        assert 'repos not initialized' in result.summary

    @pytest.mark.asyncio
    async def test_disabled_config(self, task, make_guild_ccboard):
        make_guild_ccboard.ccboard.enabled = False
        result = await task.reconcile_guild(guild_id)
        assert result.mutated is False
        assert 'disabled' in result.summary

    @pytest.mark.asyncio
    async def test_no_entries(self, task, make_guild_ccboard, entry_repo):
        entry_repo.all_for_guild = AsyncMock(return_value=[])
        result = await task.reconcile_guild(guild_id)
        assert result.kind == 'reconcile_guild'
        assert result.mutated is False
        assert 'no entries found' in result.summary

    @pytest.mark.asyncio
    async def test_iterates_all_entries_and_reports_processed(self, task, make_guild_ccboard, entry_repo, monkeypatch):
        """each entry triggers a reconcile_entry call; processed count matches"""
        e1, e2 = _make_entry(message_id), _make_entry(message_id + 1)
        entry_repo.all_for_guild = AsyncMock(return_value=[e1, e2])
        called_with = []

        async def fake_reconcile(gid, mid, *, dry_run=True):
            called_with.append(mid)
            return PassResult(kind='reconcile_entry', dry_run=dry_run, summary='no change')

        monkeypatch.setattr(task, 'reconcile_entry', fake_reconcile)
        result = await task.reconcile_guild(guild_id)
        assert set(called_with) == {message_id, message_id + 1}
        assert 'processed=2/2' in result.summary
        assert 'mutated=0' in result.summary
        assert 'skipped=0' in result.summary

    @pytest.mark.asyncio
    async def test_mutated_count_tracks_applied_entries(self, task, make_guild_ccboard, entry_repo, monkeypatch):
        entry_repo.all_for_guild = AsyncMock(return_value=[_make_entry(message_id)])

        async def fake_reconcile(gid, mid, *, dry_run=True):
            return PassResult(kind='reconcile_entry', dry_run=False, mutated=True, summary='APPLIED')

        monkeypatch.setattr(task, 'reconcile_entry', fake_reconcile)
        result = await task.reconcile_guild(guild_id, dry_run=False)
        assert result.mutated is True
        assert 'mutated=1' in result.summary

    @pytest.mark.asyncio
    async def test_dry_run_propagated_to_each_entry(self, task, make_guild_ccboard, entry_repo, monkeypatch):
        entry_repo.all_for_guild = AsyncMock(return_value=[_make_entry(message_id)])
        received_dry_run = []

        async def fake_reconcile(gid, mid, *, dry_run=True):
            received_dry_run.append(dry_run)
            return PassResult(kind='reconcile_entry', dry_run=dry_run, summary='ok')

        monkeypatch.setattr(task, 'reconcile_entry', fake_reconcile)
        await task.reconcile_guild(guild_id, dry_run=False)
        assert received_dry_run == [False]


# --- recovery tests ---


def _make_discord_msg_with_reactions(msg_id: int, emoji_strs: list[str]) -> MagicMock:
    msg = MagicMock()
    msg.id = msg_id
    reactions = []
    for es in emoji_strs:
        r = MagicMock()
        r.emoji = es
        reactions.append(r)
    msg.reactions = reactions
    return msg


def _make_board_msg(msg_id: int, author_id_val: int) -> MagicMock:
    """minimal fake Discord message for cleanup_orphans tests."""
    msg = MagicMock()
    msg.id = msg_id
    msg.author.id = author_id_val
    msg.created_at = datetime(2020, 1, 1, tzinfo=UTC)
    msg.delete = AsyncMock()
    return msg


class _FakeChannel(discord.TextChannel):
    """minimal discord.abc.Messageable subclass for discover_guild tests."""

    def __init__(self, messages: list):
        self.id = channel_id
        self.guild = MagicMock(id=guild_id, unavailable=False)
        self._messages = messages
        for message in messages:
            message.channel = self
            message.guild = self.guild
            message.reference = None
            message.snapshots = []

    def permissions_for(self, member):
        return discord.Permissions(view_channel=True, read_message_history=True)

    async def _get_channel(self):  # required by Messageable ABC
        return self

    def history(self, *args, **kwargs):
        async def _gen():
            for m in self._messages:
                yield m

        return _gen()


@pytest.fixture
def recover(make_guild_ccboard, monkeypatch):
    """component tests cover channels with no prior entries and real history pagination."""
    guild = MagicMock(id=guild_id, channels=[], active_threads=AsyncMock(return_value=[]))
    monkeypatch.setattr(maintenance.bot, 'get_guild', lambda _: guild)
    repo = AsyncMock()
    repo.load.return_value = None
    repo.save.return_value = True
    monkeypatch.setattr(maintenance, '_repo', lambda: repo)

    async def run(*, dry_run=True):
        return await maintenance.start(guild_id, 'recover', resume=False, background=False, dry_run=dry_run)

    return run


class TestDiscoverGuild:
    async def test_unavailable_guild(self, recover, monkeypatch):
        monkeypatch.setattr(maintenance.bot, 'get_guild', lambda _: None)
        with pytest.raises(guards.MaintenanceBlockedError, match='guild unavailable'):
            await recover()

    async def test_repos_not_initialized(self, recover, monkeypatch):
        monkeypatch.setattr(ccboard, '_entry_repo', None)
        monkeypatch.setattr(ccboard, '_reaction_repo', None)
        with pytest.raises(guards.MaintenanceBlockedError, match='repos not initialized'):
            await recover()

    async def test_disabled_config(self, recover, make_guild_ccboard):
        make_guild_ccboard.ccboard.enabled = False
        with pytest.raises(guards.MaintenanceBlockedError, match='disabled'):
            await recover()

    async def test_no_channels(self, recover, entry_repo):
        entry_repo.distinct_channel_ids = AsyncMock(return_value=[])
        result = await recover()
        assert result['total'] == 0
        assert result['state'] == 'complete'

    @pytest.mark.asyncio
    async def test_dry_run_counts_untracked_without_creating(self, recover, entry_repo, monkeypatch):
        """channel has one message with configured emoji and no db entry: dry_run reports found=1, mutated=False"""
        entry_repo.distinct_channel_ids = AsyncMock(return_value=[channel_id])
        entry_repo.get = AsyncMock(return_value=None)  # no existing entry

        msg = _make_discord_msg_with_reactions(message_id + 50, [emoji_star])
        mock_channel = _FakeChannel([msg])
        mock_bot = MagicMock()
        mock_bot.get_channel = MagicMock(return_value=mock_channel)
        monkeypatch.setattr(auditor_mod, '_get_bot', lambda: mock_bot)

        result = await recover(dry_run=True)
        assert result['dry_run'] is True
        assert 'created' not in result['stats']
        assert result['stats']['untracked'] == 1
        assert result['stats']['would_create'] == 1
        entry_repo.set_points.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_dry_run_skips_already_tracked_messages(self, recover, entry_repo, monkeypatch):
        """message already in db: not counted as untracked"""
        entry_repo.distinct_channel_ids = AsyncMock(return_value=[channel_id])
        existing_entry = MagicMock()
        entry_repo.get = AsyncMock(return_value=existing_entry)

        msg = _make_discord_msg_with_reactions(message_id, [emoji_star])
        mock_channel = _FakeChannel([msg])
        mock_bot = MagicMock()
        mock_bot.get_channel = MagicMock(return_value=mock_channel)
        monkeypatch.setattr(auditor_mod, '_get_bot', lambda: mock_bot)

        result = await recover(dry_run=True)
        assert result['stats']['untracked'] == 0
        assert 'created' not in result['stats']

    @pytest.mark.asyncio
    async def test_dry_run_skips_messages_without_configured_emoji(self, recover, entry_repo, monkeypatch):
        """message has an emoji not in cfg.emojis: not counted"""
        entry_repo.distinct_channel_ids = AsyncMock(return_value=[channel_id])
        entry_repo.get = AsyncMock(return_value=None)

        msg = _make_discord_msg_with_reactions(message_id + 50, ['🍕'])  # not a configured emoji
        mock_channel = _FakeChannel([msg])
        mock_bot = MagicMock()
        mock_bot.get_channel = MagicMock(return_value=mock_channel)
        monkeypatch.setattr(auditor_mod, '_get_bot', lambda: mock_bot)

        result = await recover(dry_run=True)
        assert result['stats']['untracked'] == 0

    @pytest.mark.asyncio
    async def test_apply_creates_entry_via_ensure_entry(self, recover, entry_repo, monkeypatch):
        """dry_run=False: calls _ensure_entry for untracked messages; created=1"""
        entry_repo.distinct_channel_ids = AsyncMock(return_value=[channel_id])
        entry_repo.get = AsyncMock(return_value=None)

        msg = _make_discord_msg_with_reactions(message_id + 50, [emoji_star])
        mock_channel = _FakeChannel([msg])
        mock_bot = MagicMock()
        mock_bot.get_channel = MagicMock(return_value=mock_channel)
        monkeypatch.setattr(auditor_mod, '_get_bot', lambda: mock_bot)

        created_entry = MagicMock()
        ensure_calls = []

        async def fake_ensure_entry(**kwargs):
            ensure_calls.append(kwargs)
            return created_entry

        import nova_core.ccboard.watcher as watcher_mod_ref

        monkeypatch.setattr(watcher_mod_ref, '_ensure_entry', fake_ensure_entry)

        result = await recover(dry_run=False)
        assert result['stats']['created'] == 1
        assert len(ensure_calls) == 1
        assert ensure_calls[0]['real_message_id'] == message_id + 50
        assert ensure_calls[0]['guild_id'] == guild_id
        entry_repo.set_points.assert_awaited_once_with(message_id + 50, net_points=3, positive_points=3, linked_score=False)
        entry_repo.mark_dirty.assert_awaited_once_with(message_id + 50, last_reaction_at=ensure_calls[0]['now'])

    @pytest.mark.asyncio
    async def test_unavailable_channel_is_skipped(self, recover, entry_repo, monkeypatch):
        """channel fetch fails: channel is skipped, scan continues with the next one"""
        entry_repo.distinct_channel_ids = AsyncMock(return_value=[channel_id, channel_id + 1])
        entry_repo.get = AsyncMock(return_value=None)

        msg = _make_discord_msg_with_reactions(message_id + 50, [emoji_star])
        good_channel = _FakeChannel([msg])

        mock_bot = MagicMock()

        def get_channel_side_effect(cid):
            return None  # force fetch_channel path

        async def fetch_channel_side_effect(cid):
            if cid == channel_id:
                raise discord.NotFound(MagicMock(), 'not found')
            return good_channel

        mock_bot.get_channel = MagicMock(side_effect=get_channel_side_effect)
        mock_bot.fetch_channel = AsyncMock(side_effect=fetch_channel_side_effect)
        monkeypatch.setattr(auditor_mod, '_get_bot', lambda: mock_bot)

        result = await recover(dry_run=True)
        # only the good channel was scanned; one untracked message found
        assert result['stats']['skipped_channels'] == 1
        assert result['completed'] == 2
        assert result['stats']['untracked'] == 1


class TestCleanupOrphans:
    @pytest.fixture
    def task(self):
        return AuditorTask()

    @pytest.mark.asyncio
    async def test_repos_not_initialized(self, task, monkeypatch):
        monkeypatch.setattr(ccboard, '_entry_repo', None)
        monkeypatch.setattr(ccboard, '_reaction_repo', None)
        result = await task.cleanup_orphans(guild_id)
        assert result.kind == 'cleanup_orphans'
        assert result.mutated is False
        assert 'repos not initialized' in result.summary

    @pytest.mark.asyncio
    async def test_disabled_config(self, task, make_guild_ccboard):
        make_guild_ccboard.ccboard.enabled = False
        result = await task.cleanup_orphans(guild_id)
        assert 'ccboard disabled' in result.summary

    @pytest.mark.asyncio
    async def test_no_channel_configured(self, task, make_guild_ccboard):
        make_guild_ccboard.ccboard.channel_id = 0
        result = await task.cleanup_orphans(guild_id)
        assert 'channel_id not configured' in result.summary

    @pytest.mark.asyncio
    async def test_dry_run_detects_orphans(self, task, make_guild_ccboard, entry_repo, monkeypatch):
        """bot message with no DB twin older than grace period: reported as orphan candidate"""
        orphan_msg = _make_board_msg(message_id + 100, bot_user_id)
        entry_repo.get_by_starboard_message = AsyncMock(return_value=None)

        mock_bot = MagicMock()
        mock_bot.user.id = bot_user_id
        mock_bot.get_channel = MagicMock(return_value=_FakeChannel([orphan_msg]))
        monkeypatch.setattr(auditor_mod, '_get_bot', lambda: mock_bot)

        result = await task.cleanup_orphans(guild_id, dry_run=True)
        assert result.kind == 'cleanup_orphans'
        assert result.mutated is False
        assert 'orphans=1' in result.summary
        assert 'would_delete=0' in result.summary

    @pytest.mark.asyncio
    async def test_skips_non_bot_messages(self, task, make_guild_ccboard, entry_repo, monkeypatch):
        """messages not authored by the bot are ignored regardless of DB state"""
        user_msg = _make_board_msg(message_id + 101, reactor_a)
        entry_repo.get_by_starboard_message = AsyncMock(return_value=None)

        mock_bot = MagicMock()
        mock_bot.user.id = bot_user_id
        mock_bot.get_channel = MagicMock(return_value=_FakeChannel([user_msg]))
        monkeypatch.setattr(auditor_mod, '_get_bot', lambda: mock_bot)

        result = await task.cleanup_orphans(guild_id, dry_run=True)
        assert 'orphans=0' in result.summary

    @pytest.mark.asyncio
    async def test_skips_messages_with_db_twin(self, task, make_guild_ccboard, entry_doc, entry_repo, monkeypatch):
        """bot message that has a DB twin is not an orphan"""
        tracked_msg = _make_board_msg(message_id + 102, bot_user_id)
        entry_repo.get_by_starboard_message = AsyncMock(return_value=entry_doc)

        mock_bot = MagicMock()
        mock_bot.user.id = bot_user_id
        mock_bot.get_channel = MagicMock(return_value=_FakeChannel([tracked_msg]))
        monkeypatch.setattr(auditor_mod, '_get_bot', lambda: mock_bot)

        result = await task.cleanup_orphans(guild_id, dry_run=True)
        assert 'orphans=0' in result.summary

    @pytest.mark.asyncio
    async def test_apply_deletes_orphan(self, task, make_guild_ccboard, entry_repo, monkeypatch):
        """dry_run=False: orphan is deleted from Discord and deleted=1 reported"""
        orphan_msg = _make_board_msg(message_id + 103, bot_user_id)
        entry_repo.get_by_starboard_message = AsyncMock(return_value=None)

        mock_bot = MagicMock()
        mock_bot.user.id = bot_user_id
        mock_bot.get_channel = MagicMock(return_value=_FakeChannel([orphan_msg]))
        monkeypatch.setattr(auditor_mod, '_get_bot', lambda: mock_bot)

        result = await task.cleanup_orphans(guild_id, dry_run=False)
        assert result.mutated is True
        assert 'deleted=1' in result.summary
        orphan_msg.delete.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_channel_unavailable(self, task, make_guild_ccboard, monkeypatch):
        """ccboard channel fetch fails: returns a Failed summary"""
        mock_bot = MagicMock()
        mock_bot.user.id = bot_user_id
        mock_bot.get_channel = MagicMock(return_value=None)
        mock_bot.fetch_channel = AsyncMock(side_effect=discord.NotFound(MagicMock(), 'not found'))
        monkeypatch.setattr(auditor_mod, '_get_bot', lambda: mock_bot)

        result = await task.cleanup_orphans(guild_id)
        assert 'Failed' in result.summary
        assert 'unavailable' in result.summary


async def test_recount_rejects_another_guild(make_guild_ccboard, entry_doc, monkeypatch):
    entry_doc.guild_id = guild_id + 1
    fetch = AsyncMock()
    monkeypatch.setattr('nova_core.ccboard.inventory._read', fetch)
    result = await auditor_task.reconcile_entry(guild_id, message_id, dry_run=False)
    assert 'no ccboard entry' in result.summary
    fetch.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('dry_run', [True, False])
async def test_excluded_pair_survives_discovery_and_cleanup(task, recover, make_guild_ccboard, entry_repo, monkeypatch, dry_run):
    historical = _make_board_msg(message_id + 1, bot_user_id)
    original = _make_discord_msg_with_reactions(message_id, [emoji_star])
    make_guild_ccboard.ccboard.migration_exclusions = {str(message_id): str(historical.id)}
    entry_repo.distinct_channel_ids = AsyncMock(return_value=[channel_id])
    entry_repo.get = AsyncMock(return_value=None)
    entry_repo.get_by_starboard_message = AsyncMock(return_value=None)
    bot = MagicMock()
    bot.user.id = bot_user_id
    bot.get_channel.side_effect = [_FakeChannel([original]), _FakeChannel([historical])]
    monkeypatch.setattr(auditor_mod, '_get_bot', lambda: bot)

    discovery = await recover(dry_run=dry_run)
    cleanup = await task.cleanup_orphans(guild_id, dry_run=dry_run)
    assert discovery['stats']['untracked'] == 0
    assert cleanup.details['orphans'] == 0
    historical.delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_mixed_reaction_types_use_pycord_user_lists(task, make_guild_ccboard, patch_fetch_message, reaction_repo):
    """exercise real pycord pagination with only the HTTP boundary stubbed."""
    make_guild_ccboard.ccboard.emojis[emoji_skull] = -2
    make_guild_ccboard.ccboard.weights_updated_at = 1000
    stale = _db_reaction(reactor_b, emoji_skull, is_super=True, point_value=-1, reacted_at=100)
    reaction_repo.list_for_message.return_value = [stale]
    msg = MagicMock(id=message_id)
    msg.guild.get_member.side_effect = _user
    getter = AsyncMock(side_effect=[[{'id': str(reactor_b)}], [{'id': str(reactor_a)}]])
    msg._state.http.get_reaction_users = getter
    msg.reactions = [discord.Reaction(message=msg, emoji=emoji_skull, data={'count': 2, 'count_details': {'normal': 1, 'burst': 1}})]
    patch_fetch_message(msg)

    result = await task.reconcile_entry(guild_id, message_id, dry_run=False)
    assert result.mutated
    assert {call.kwargs['type'] for call in getter.await_args_list} == {0, 1}
    votes = [call.args[0] for call in reaction_repo.upsert_active.await_args_list]
    assert {vote.user_id: vote.point_value for vote in votes} == {reactor_a: -2, reactor_b: -3}
    assert 'recount=1' in result.summary


@pytest.mark.asyncio
async def test_failed_burst_list_does_not_remove_missing_votes(task, make_guild_ccboard, patch_fetch_message, reaction_repo):
    msg = MagicMock(id=message_id)
    msg.guild.get_member.side_effect = _user
    msg._state.http.get_reaction_users = AsyncMock(side_effect=[TimeoutError(), [{'id': str(reactor_a)}]])
    msg.reactions = [discord.Reaction(message=msg, emoji=emoji_star, data={'count': 2, 'count_details': {'normal': 1, 'burst': 1}})]
    patch_fetch_message(msg)
    reaction_repo.list_for_message.return_value = [_db_reaction(reactor_b, emoji_star, is_super=True)]
    await task.reconcile_entry(guild_id, message_id, dry_run=False)
    reaction_repo.soft_delete.assert_not_awaited()
    assert reaction_repo.upsert_active.await_args.args[0].user_id == reactor_a


def test_linked_author_recount_strips_the_actual_voter(cfg):
    cfg.account_links = {str(reactor_a): str(author_id)}
    live = [_LiveReaction(reactor_a, emoji_star, False, False), _LiveReaction(reactor_b, emoji_fire, False, False)]
    diff = _compute_diff(live_rows=live, db_active={}, credited_author_id=author_id, partial=False, cfg=cfg)
    assert diff.to_strip_from_discord == live[:1]
    assert diff.to_add == live[1:]


@pytest.mark.parametrize('dry_run', [True, False])
async def test_discovery_skips_board_outputs_but_keeps_ordinary_posts(recover, entry_repo, entry_doc, monkeypatch, dry_run):
    from nova_core.client import core

    entry_repo.distinct_channel_ids = AsyncMock(return_value=[ccboard_channel_id])
    entry_repo.get.return_value = None
    entry_repo.get_by_starboard_message.side_effect = lambda key: entry_doc if key == 101 else None
    entry_repo.get_by_display_message.side_effect = lambda key: entry_doc if key == 102 else None
    messages = [_make_discord_msg_with_reactions(key, [emoji_star]) for key in range(101, 105)]
    for message in messages:
        message.author.id = bot_user_id
        message.content = f'**30 points** | https://discord.com/channels/{guild_id}/{channel_id}/{message_id}'
    messages[-1].author.id = author_id
    bot = MagicMock()
    bot.user.id = bot_user_id
    bot.get_channel.return_value = _FakeChannel(messages)
    monkeypatch.setattr(core, 'bot', bot)
    create = AsyncMock(return_value=entry_doc)
    monkeypatch.setattr(watcher_mod, '_ensure_entry', create)
    stats = (await recover(dry_run=dry_run))['stats']
    assert stats['skipped_displays'] == 3
    assert stats['untracked'] == 1
    if dry_run:
        create.assert_not_awaited()
    else:
        assert create.await_count == 1
        assert create.await_args.kwargs['real_message_id'] == 104


async def test_duplicate_report_traces_chains_and_preserves_votes(make_guild_ccboard, entry_repo, reaction_repo):
    cfg = make_guild_ccboard.ccboard
    cfg.account_links = {'20': '2'}
    rows = {key: {'channel_id': channel_id, 'author_id': bot_user_id} for key in range(101, 108)}
    rows[101].update(author_id=1, starboard_message_id=102, display_message_ids=[104])
    rows[102]['starboard_message_id'] = 103
    rows[103]['starboard_message_id'] = 999
    rows[105]['snapshot'] = {'content': {'text': f'⭐ **3** | https://discord.com/channels/{guild_id}/{channel_id}/101'}}
    rows[106]['starboard_message_id'] = 107
    rows[107]['starboard_message_id'] = 106
    entry_repo.duplicate_audit_rows = AsyncMock(return_value=rows)
    reaction_repo.guild_votes = AsyncMock(return_value={101: {2: 5, 3: 2}, 102: {1: 5, 20: 5, 3: -2, 4: 6}})
    report = await auditor_mod.duplicate_report(make_guild_ccboard, bot_user_id)
    duplicate, nested, display, legacy, cycle_a, cycle_b = report['duplicates']
    assert duplicate['votes'] == {'ignored': 1, 'overlap': 1, 'additional': {'4': 6}, 'conflicts': {'3': {'original': 2, 'duplicate': -2}}}
    assert nested['post'] == f'https://discord.com/channels/{guild_id}/{ccboard_channel_id}/999'
    assert display['post'] is None
    assert all(row['original'].endswith('/101') for row in (duplicate, nested, display, legacy))
    assert cycle_a['original'] is cycle_b['votes'] is None
    entry_repo.set_points.assert_not_awaited()
    reaction_repo.upsert_active.assert_not_awaited()


@pytest.fixture
def duplicate_case(make_guild_ccboard, entry_repo, reaction_repo, entry_doc, monkeypatch):
    from nova_core.ccboard import duplicates

    guild = make_guild_ccboard
    guild.ccboard.enabled = False
    entry_doc.starboard_message_id = 222
    duplicate = entry_doc.model_copy(deep=True)
    duplicate.message_id = duplicate.snapshot.message_id = 222
    duplicate.author_id = duplicate.snapshot.author.id = bot_user_id
    duplicate.channel_id = duplicate.snapshot.channel_id = ccboard_channel_id
    duplicate.snapshot.author.bot = True
    duplicate.starboard_message_id = 333
    rows = {doc.message_id: doc.model_dump() for doc in (entry_doc, duplicate)}
    entry_repo.duplicate_audit_rows = AsyncMock(return_value=rows)
    entry_repo.get.side_effect = {222: duplicate, message_id: entry_doc}.get
    entry_repo.delete_duplicate = AsyncMock(return_value=True)
    reaction_repo.guild_votes = AsyncMock(return_value={message_id: {reactor_a: 1}})
    reaction_repo.list_for_message.side_effect = lambda key, **_: [_db_reaction(reactor_a, emoji_star)] if key == message_id else []
    bot = MagicMock()
    bot.user.id = bot_user_id
    channel = _FakeChannel([])
    message = MagicMock(id=333, reactions=[], content=f'**10 points** | https://discord.com/channels/{guild_id}/{ccboard_channel_id}/222')
    message.channel.id = ccboard_channel_id
    message.guild = channel.guild
    message.author.id = bot_user_id
    message.delete = AsyncMock()
    channel.fetch_message = AsyncMock(return_value=message)
    bot.get_channel.return_value = channel
    monkeypatch.setattr(duplicates, 'bot', bot)
    monkeypatch.setattr(maintenance, 'status', AsyncMock(return_value={'state': 'interrupted'}))
    return guild, rows, channel, message


@pytest.mark.parametrize('case', ['shared', 'cycle', 'author', 'link', 'live', 'partial', 'forbidden', 'stored', 'new_vote'])
async def test_duplicate_removal_skips_unsafe_targets(duplicate_case, case, entry_repo, reaction_repo, monkeypatch):
    from nova_core.ccboard import duplicates

    guild, rows, channel, message = duplicate_case
    if case == 'shared':
        rows[message_id]['display_message_ids'] = [333]
    elif case == 'cycle':
        rows[222]['starboard_message_id'] = message_id
    elif case == 'author':
        message.author.id += 1
    elif case == 'link':
        message.content = message.content.replace('/222', '/223')
    elif case in ('live', 'partial'):
        message.reactions = [MagicMock(emoji=emoji_star, count=1)]
        monkeypatch.setattr(auditor_mod, 'collect_live_reactions', AsyncMock(return_value=([_live(reactor_b, emoji_star)], case == 'partial')))
    elif case == 'forbidden':
        channel.fetch_message.side_effect = discord.Forbidden(MagicMock(status=403), 'private')
    elif case == 'stored':
        reaction_repo.guild_votes.return_value[222] = {reactor_b: 1}
        reaction_repo.list_for_message.side_effect = lambda key, **_: [_db_reaction(reactor_b if key == 222 else reactor_a, emoji_star)]
    elif case == 'new_vote':
        reaction_repo.list_for_message.side_effect = lambda key, **_: [_db_reaction(reactor_b, emoji_star)]

    revision = (await auditor_mod.duplicate_report(guild, bot_user_id))['revision']
    result = await duplicates.remove_duplicates(guild, revision)
    assert result['skipped']
    entry_repo.delete_duplicate.assert_not_awaited()
    reaction_repo.soft_delete_all_for_message.assert_not_awaited()
    message.delete.assert_not_awaited()


async def test_duplicate_removal_requires_pause_and_fresh_review(duplicate_case, entry_repo):
    from nova_core.ccboard import duplicates

    guild, rows, channel, message = duplicate_case
    revision = (await auditor_mod.duplicate_report(guild, bot_user_id))['revision']
    guild.ccboard.enabled = True
    with pytest.raises(guards.MaintenanceBlockedError, match='disable ccboard'):
        await duplicates.remove_duplicates(guild, revision)
    guild.ccboard.enabled = False
    maintenance.status.return_value = {'state': 'running'}
    with pytest.raises(guards.MaintenanceBlockedError, match='still running'):
        await duplicates.remove_duplicates(guild, revision)
    maintenance.status.return_value = {'state': 'complete'}
    rows[222]['starboard_message_id'] = 444
    with pytest.raises(guards.MaintenanceBlockedError, match='report changed'):
        await duplicates.remove_duplicates(guild, revision)
    assert guild.id not in guards.running
    entry_repo.delete_duplicate.assert_not_awaited()
    channel.fetch_message.assert_not_awaited()
    message.delete.assert_not_awaited()


@pytest.mark.parametrize('missing', [True, False])
async def test_duplicate_removal_deletes_only_nested_post(duplicate_case, entry_repo, reaction_repo, missing):
    from nova_core.ccboard import duplicates

    guild, _, channel, message = duplicate_case
    if missing:
        channel.fetch_message.side_effect = discord.NotFound(MagicMock(status=404), {'code': 10008, 'message': 'unknown message'})
    revision = (await auditor_mod.duplicate_report(guild, bot_user_id))['revision']
    result = await duplicates.remove_duplicates(guild, revision)
    assert result['missing' if missing else 'deleted'] == 1
    channel.fetch_message.assert_awaited_once_with(333)
    assert message.delete.await_count == int(not missing)
    assert entry_repo.delete_duplicate.await_args.args[0].message_id == 222
    assert reaction_repo.soft_delete_all_for_message.await_args.args == (222,)


def test_source_inventory_preserves_unknown_and_conflicting_locations(entry_doc):
    from nova_core.ccboard.documents import DisplayLocation
    from nova_core.ccboard.sources import source_channels

    entry_doc.display_message_ids = [101, 102, 103]
    entry_doc.display_locations = [DisplayLocation(message_id=103, channel_id=203)]
    vote = _db_reaction(7, emoji_star)
    rows = [
        vote.model_copy(update={'source_message_id': 101, 'source_channel_id': 201, 'removed': True}),
        vote.model_copy(update={'source_message_id': 102, 'source_channel_id': 202, 'guild_id': test_guild + 1}),
        vote.model_copy(update={'source_message_id': 102, 'source_channel_id': 202, 'message_id': message_id + 1}),
        vote.model_copy(update={'source_message_id': 103, 'source_channel_id': 303}),
        vote.model_copy(update={'source_message_id': 104, 'source_channel_id': 204}),
        vote.model_copy(update={'source_message_id': 105, 'source_channel_id': 205, 'removed': True}),
    ]
    expected = {message_id: channel_id, 101: 201, 102: None, 103: None, 104: 204}
    assert source_channels(entry_doc, ccboard_channel_id, rows) == expected
    assert source_channels(entry_doc, ccboard_channel_id, reversed(rows)) == expected


def test_reconcile_preserves_tracked_source_and_protects_unreadable_votes(entry_doc, cfg):
    from nova_core.ccboard.inventory import Inventory
    from nova_core.ccboard.reconcile import _diff

    old = _db_reaction(reactor_a, emoji_star)
    other = _db_reaction(reactor_b, emoji_fire)
    target = MagicMock(entry=entry_doc, settings=cfg, votes={reactor_a: old, reactor_b: other}, channels={message_id: channel_id, 10: ccboard_channel_id})
    scan = Inventory(target, rows={10: [_live(reactor_a, emoji_fire), _live(reactor_b, emoji_star)], message_id: [_live(reactor_a, emoji_star)]})
    diff = _diff(scan)
    assert diff.matching_count == 1
    assert diff.to_replace[0][0].source_message_id == 10
    assert diff.to_replace[0][0].source_channel_id == ccboard_channel_id
    scan.incomplete.add(message_id)
    assert not _diff(scan).has_changes


def test_reconcile_selects_deterministic_source_and_super(entry_doc, cfg):
    from nova_core.ccboard.inventory import Inventory
    from nova_core.ccboard.reconcile import _diff

    target = MagicMock(entry=entry_doc, settings=cfg, votes={}, channels={message_id: channel_id, 10: ccboard_channel_id})
    scan = Inventory(target, rows={message_id: [_live(reactor_a, emoji_fire)], 10: [_live(reactor_a, emoji_star), _live(reactor_a, emoji_star, is_super=True)]})
    for _ in range(2):
        diff = _diff(scan)
        assert diff.to_add[0].source_message_id == 10
        assert diff.to_add[0].is_super
        assert len(diff.to_strip_extras) == 2
        scan.rows = dict(reversed(scan.rows.items()))
    scan.rows = {source: [_live(reactor_a, emoji_star)] for source in target.channels}
    assert len(_diff(scan).to_strip_extras) == 1


async def test_board_scan_rotates_and_resumes_from_oldest_message(make_guild_ccboard, public_channels, monkeypatch):
    """the component history test covers the actual reconcile callback behind this cursor test."""
    from nova_core.tasks import message_backfill as tasks

    assert tasks.board_scan_task in ccboard.manifest.tasks
    guild = public_channels(1).guild
    guild.id = make_guild_ccboard.id
    channels = {i: public_channels(i) for i in (1, 2)}
    scan = tasks.BoardScanTask()
    monkeypatch.setattr(tasks, 'bot', MagicMock(get_channel=channels.get))
    monkeypatch.setattr(tasks.message_backfill_task, '_collect_channels', AsyncMock(return_value=list(channels.values())))
    check = AsyncMock()
    monkeypatch.setattr(tasks, 'reconcile_board_message', check)
    from datetime import UTC, datetime

    before = discord.utils.time_snowflake(datetime.now(UTC)) - 10000
    channels[1].history.return_value.__aiter__.return_value = [MagicMock(id=before - i) for i in range(100)]
    channels[2].history.return_value.__aiter__.return_value = []
    await scan.scan_page(guild)
    assert check.await_count == 100
    await scan.scan_page(guild)
    channels[2].history.assert_called_once()
    channels[1].history.return_value.__aiter__.return_value = []
    await scan.scan_page(guild)
    assert channels[1].history.call_args.kwargs['before'].id == before - 99
    assert not scan.pending[guild.id]
