# SPDX-License-Identifier: Apache-2.0
"""tests.unit.test_ccboard_maintenance | linked maintenance pacing and leases."""

import asyncio
from collections import deque
from unittest.mock import AsyncMock, Mock

import pytest

from nova_core.ccboard import maintenance


async def test_shared_window_only_waits_for_unused_time(monkeypatch):
    starts = deque(maxlen=2)
    monkeypatch.setattr(maintenance, '_edit_starts', starts)
    monkeypatch.setattr(maintenance, 'time', Mock(monotonic=Mock(side_effect=[1, 1.25, 1.75, 2, 2])))
    pause = AsyncMock()
    monkeypatch.setattr(maintenance, 'sleep', pause)
    for _ in range(3):
        await maintenance._wait_for_capacity()
    pause.assert_awaited_once_with(0.25)
    assert list(starts) == [1.25, 2]


@pytest.mark.parametrize('lost', [True, False])
async def test_slow_edit_renews_without_advancing(monkeypatch, lost):
    progress = maintenance.Progress(operation='linked', fingerprint='test', total=1, stats={})
    guild = Mock(id=1)
    ready = asyncio.Event()
    stopped = asyncio.Event()

    async def edit(*args):
        try:
            await ready.wait()
            return 'edited'
        finally:
            stopped.set()

    async def save(*args):
        assert progress.completed == 0
        if lost:
            raise RuntimeError('lease lost')
        ready.set()

    monkeypatch.setattr(maintenance, '_LEASE_SECONDS', 0.03)
    monkeypatch.setattr(maintenance, '_wait_for_capacity', AsyncMock())
    monkeypatch.setattr(maintenance.guards, 'check_board_settings', Mock())
    monkeypatch.setattr(maintenance, '_edit_one', edit)
    monkeypatch.setattr(maintenance, '_save', save)
    result = maintenance._linked_edit(guild, progress, 2, 3)
    if lost:
        with pytest.raises(RuntimeError, match='lease lost'):
            await result
    else:
        assert await result == 'edited'
    assert stopped.is_set()


def test_retired_checkpoint_can_be_read_but_cannot_resume():
    previous = maintenance.Progress(operation='convert', state='interrupted', fingerprint='old', total=1, stats={})
    assert previous.report()['operation'] == 'convert'
    with pytest.raises(maintenance.MaintenanceBlockedError, match='fresh maintenance'):
        maintenance._check_previous(previous, 'recover', resume=True)
    maintenance._check_previous(previous, 'recover', resume=False)
