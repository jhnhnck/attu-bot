# SPDX-License-Identifier: Apache-2.0
"""tests.python.unit.test_ccboard_overrides | conversion-only corrections."""

from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from nova_core.ccboard.migration import _empty_stats
from nova_core.ccboard.overrides import ConversionBlockedError, apply_overrides
from nova_core.config import GuildCCBoard
from nova_core.starboard.documents import StarredMessageDocument


def _entry(message_id, reactions):
    return StarredMessageDocument(message_id=message_id, channel_id=10, guild_id=20, author_id=30, reactions=reactions)


@pytest.mark.parametrize('reverse', [False, True])
async def test_explicit_decisions_resolve_conflicts_after_collapsing_legacy_votes(reverse):
    original = _entry(1, {'up': [4, 5, 6]})
    original.super_reactions = {'up': [6]}
    duplicate = _entry(2, {'down': [4, 5]})
    rows = [duplicate, original] if reverse else [original, duplicate]
    before = [row.model_dump() for row in rows]
    cfg = GuildCCBoard(
        emojis={'up': 2, 'down': -2},
        migration_overrides={
            '2': {'expected_post_id': None, 'merge_into': '1'},
            '1': {'expected_post_id': None, 'votes': {'4': None, '5': {'emoji': 'down', 'is_super': True}}},
        },
    )
    stats = _empty_stats()
    (result,) = await apply_overrides(rows, cfg, AsyncMock(), stats)
    assert result.message_id == 1
    assert result.reactions == {}
    assert result.super_reactions == {'up': [6], 'down': [5]}
    assert stats['collapsed_votes'] == 1
    assert stats['merge_overlap_votes'] == 2
    assert stats['removed_votes'] == stats['replaced_votes'] == 1
    assert [row.model_dump() for row in rows] == before


async def test_unknown_legacy_weight_cannot_be_hidden_by_vote_edit():
    row = _entry(1, {'unknown': [4], 'up': [4]})
    cfg = GuildCCBoard(emojis={'up': 2}, migration_overrides={'1': {'expected_post_id': None, 'votes': {'4': None}}})
    with pytest.raises(ConversionBlockedError, match='legacy emoji'):
        await apply_overrides([row], cfg, AsyncMock(), _empty_stats())


async def test_detach_post_only_changes_import():
    row = _entry(1, {})
    row.starboard_message_id = 42
    row.reply_created = True
    cfg = GuildCCBoard(migration_overrides={'1': {'expected_post_id': '42', 'post_id': None}})
    (result,) = await apply_overrides([row], cfg, AsyncMock(), _empty_stats())
    assert result.starboard_message_id is None
    assert not result.reply_created
    assert row.starboard_message_id == 42
    assert row.reply_created


@pytest.mark.parametrize('target', ['1', '2', '3'])
def test_merge_must_point_directly_to_retained_entry(target):
    with pytest.raises(ValidationError):
        GuildCCBoard(migration_overrides={'1': {'expected_post_id': None, 'merge_into': '2'}, '2': {'expected_post_id': None, 'merge_into': target}})


async def test_changed_post_report_lists_all_conflicts_before_merge_or_vote_edits():
    rows = [_entry(i, {}) for i in (1, 2, 3)]
    rows[0].starboard_message_id = 42
    rows[2].starboard_message_id = 43
    cfg = GuildCCBoard(
        channel_id=11,
        migration_overrides={
            '1': {'expected_post_id': None, 'merge_into': '3'},
            '2': {'expected_post_id': '44', 'votes': {'5': None}},
            '3': {'expected_post_id': '43', 'reply_to': None},
        },
    )
    repo = AsyncMock()
    with pytest.raises(ConversionBlockedError) as blocked:
        await apply_overrides(rows, cfg, repo, _empty_stats())
    assert blocked.value.reason.splitlines()[1:] == [
        'original https://discord.com/channels/20/10/1 expected unlinked, found https://discord.com/channels/20/11/42',
        'original https://discord.com/channels/20/10/2 expected 44, found unlinked',
    ]
    repo.get.assert_not_awaited()
