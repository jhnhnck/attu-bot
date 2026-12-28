# SPDX-License-Identifier: Apache-2.0
"""tests.unit.test_ccboard_blame | private vote reporting and page controls."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from nova_core.ccboard import inventory
from nova_core.ccboard.blame import BlameView, vote_pages
from nova_core.ccboard.documents import ReactionDocument
from nova_core.config import GuildCCBoard


@pytest.fixture
def report(monkeypatch):
    monkeypatch.setattr(inventory, 'visible', lambda caller, channel: True)
    caller = MagicMock(id=90, guild=MagicMock(id=1))
    entry = MagicMock(guild_id=1, author_id=99, effective_author_id=None, net_points=0, positive_points=0)
    target = MagicMock(caller_id=90, entry=entry, settings=GuildCCBoard(account_links={'12': '11'}), channels={4: 5}, votes={})
    return target, caller


def vote(user, points, time=10, **kwargs):
    return ReactionDocument(message_id=4, guild_id=1, author_id=99, user_id=user, emoji_str='⭐', point_value=points, reacted_at=time, source_message_id=4, source_channel_id=5, **kwargs)


def test_signed_order_and_linked_primary_tie(report):
    target, caller = report
    target.votes = {v.user_id: v for v in [vote(12, 3, is_super=True), vote(11, -3), vote(14, 1), vote(13, 1), vote(15, 1, 0), vote(16, 10, removed=True), vote(99, 4)]}
    (page,) = vote_pages(target, caller)
    assert '0 points** · 6 tracked · 4 counted' in page
    assert 'differs' in page
    rows = page.splitlines()[2:]
    assert len(rows) == 6
    for row, user in zip(rows, [99, 12, 15, 13, 14, 11], strict=True):
        assert f'<@{user}>' in row
        assert ('not counted' in row) == (user in (99, 12))
    assert 'super +3' in rows[1]
    assert 'tracked at unknown' in rows[2]
    assert '-3' in rows[-1]


def test_missing_location_and_empty(report):
    target, caller = report
    assert vote_pages(target, caller) == ['no active votes tracked for that message']
    target.entry.net_points = 9
    assert 'no active voter records' in vote_pages(target, caller)[0]
    target.votes[10] = vote(10, 1)
    target.channels.clear()
    (page,) = vote_pages(target, caller)
    assert 'totals hidden' in page
    assert '<@' not in page
    assert '9' not in page


async def test_private_navigation(report, monkeypatch):
    """component tests exercise real ownership reads replaced here to isolate pycord callbacks."""
    target, caller = report
    target.votes = {i: vote(i, 1) for i in range(100, 151)}
    pages = vote_pages(target, caller)
    assert len(pages) > 1
    assert all(len(page) <= 2000 for page in pages)
    validate = AsyncMock()
    monkeypatch.setattr(inventory, 'validate_target', validate)
    origin = AsyncMock()
    view = BlameView(target, origin)
    assert view.to_components()[0]['components'][0]['disabled']
    interaction = AsyncMock(guild_id=1, user=MagicMock(id=91))
    await view.next_page.callback(interaction)
    assert interaction.response.send_message.await_args.kwargs['ephemeral']
    validate.assert_not_awaited()
    interaction.user = caller
    await view.next_page.callback(interaction)
    sent = interaction.edit_original_response.await_args.kwargs
    assert sent['content'] == pages[1]
    assert sent['allowed_mentions'].to_dict()['parse'] == []
    assert not view.previous.disabled
    validate.side_effect = inventory.SourceError
    await view.previous.callback(interaction)
    assert interaction.edit_original_response.await_args.kwargs['view'] is None
    await BlameView(target, origin).on_timeout()
    origin.edit_original_response.assert_awaited_once_with(view=None)
