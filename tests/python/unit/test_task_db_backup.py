# SPDX-License-Identifier: Apache-2.0
"""tests.python.unit.test_task_db_backup | tests for DatabaseBackupTask."""

import os
import tarfile
import time
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bson import BSON
from freezegun import freeze_time

from nova_core.tasks.db_backup import DatabaseBackupTask, _cleanup_old_backups, _next_daily_at


# --- helpers ---


def _make_task() -> DatabaseBackupTask:
    """Return a fresh, unregistered task instance."""
    return DatabaseBackupTask()


def _make_config(path: str = '/backups', time: str = '03:00'):
    backup = MagicMock()
    backup.path = path
    backup.time = time

    database = MagicMock()
    database.url = 'mongodb://localhost:27017'
    database.name = 'testdb'

    cfg = MagicMock()
    cfg.backup = backup
    cfg.database = database
    cfg.wait_for_init = AsyncMock(return_value=True)
    return cfg


def _make_proc(returncode: int = 0) -> AsyncMock:
    mock = AsyncMock()
    mock.returncode = returncode
    mock.communicate = AsyncMock(return_value=(b'', b''))
    return mock


# --- _next_daily_at ---


class TestNextDailyAt:
    @freeze_time('2026-02-24 12:00:00', tz_offset=0)
    def test_returns_future_datetime(self):
        result = _next_daily_at('03:00')
        assert result > datetime.now().astimezone()

    @freeze_time('2026-02-24 12:00:00', tz_offset=0)
    def test_correct_time(self):
        result = _next_daily_at('17:30')
        assert result.hour == 17
        assert result.minute == 30

    @freeze_time('2026-02-24 03:00:30', tz_offset=0)  # just past 03:00
    def test_advances_by_one_day_when_already_passed(self):
        result = _next_daily_at('03:00')
        # 30s past target - should be tomorrow
        delta = (result - datetime.now().astimezone()).total_seconds()
        assert delta > 60 * 60 * 23  # at least 23 hours away

    @freeze_time('2026-02-24 02:59:00', tz_offset=0)  # 1 min before
    def test_returns_today_when_upcoming(self):
        result = _next_daily_at('03:00')
        # 1 minute away - should NOT jump a day
        delta = (result - datetime.now().astimezone()).total_seconds()
        assert 0 < delta < 120


# --- on_start ---


class TestOnStart:
    async def test_disabled_when_path_empty(self):
        task = _make_task()
        cfg = _make_config(path='')

        with patch('nova_core.tasks.db_backup.config', cfg), patch('shutil.which', return_value='/usr/bin/mongodump'):
            await task.on_start()

        assert task._enabled is False

    async def test_disabled_when_mongodump_missing(self):
        task = _make_task()
        cfg = _make_config(path='/backups')

        with patch('nova_core.tasks.db_backup.config', cfg), patch('shutil.which', return_value=None):
            await task.on_start()

        assert task._enabled is False

    async def test_enabled_when_configured(self):
        task = _make_task()
        cfg = _make_config(path='/backups')

        with patch('nova_core.tasks.db_backup.config', cfg), patch('shutil.which', return_value='/usr/bin/mongodump'):
            await task.on_start()

        assert task._enabled is True


# --- next_run ---


class TestNextRun:
    async def test_returns_far_future_when_disabled(self):
        task = _make_task()
        task._enabled = False
        result = await task.next_run()
        assert result is not None
        delta = (result - datetime.now().astimezone()).total_seconds()
        assert delta > 60 * 60 * 24 * 300  # at least 300 days

    @freeze_time('2026-02-24 12:00:00', tz_offset=0)
    async def test_returns_next_scheduled_time_when_enabled(self):
        task = _make_task()
        task._enabled = True

        cfg = _make_config(time='03:00')
        with patch('nova_core.tasks.db_backup.config', cfg):
            result = await task.next_run()

        assert result is not None
        # frozen at 12:00, target is 03:00 - already past, so should be tomorrow (15h away)
        delta = (result - datetime.now().astimezone()).total_seconds()
        assert delta > 60 * 60 * 14  # tomorrow's 03:00 is ~15h from noon


# --- run ---


class TestRun:
    async def test_no_op_when_disabled(self):
        task = _make_task()
        task._enabled = False

        with patch('asyncio.create_subprocess_exec') as mock_exec:
            await task.run()
            mock_exec.assert_not_called()

    @freeze_time('2026-12-23 22:00:00')
    async def test_real_archive_without_external_compressor(self, tmp_path, monkeypatch):
        """only mongodump is simulated. exercise compression, verification and restore layout."""
        task = _make_task()
        task._enabled = True
        cfg = _make_config(path=str(tmp_path))
        payload = BSON.encode({'config_type': 'system', 'version': '2.5.5'})

        async def dump(*args, **kwargs):
            assert args[0] == 'mongodump'
            assert f'--uri={cfg.database.url}' in args
            assert '--db=testdb' in args
            output = Path(next(arg.removeprefix('--out=') for arg in args if arg.startswith('--out='))) / 'testdb'
            output.mkdir(parents=True)
            (output / 'global_config.bson').write_bytes(payload)
            (output / 'messages.bson').touch()
            (output / 'messages.metadata.json').write_text('{}')
            return _make_proc()

        monkeypatch.setenv('PATH', '')
        with patch('nova_core.tasks.db_backup.config', cfg), patch('asyncio.create_subprocess_exec', side_effect=dump):
            await task.run()

        timestamp = '2026-12-23_220000'
        with tarfile.open(tmp_path / f'{timestamp}.tar.bz2', 'r:bz2') as archive:
            assert archive.extractfile(f'{timestamp}/testdb/global_config.bson').read() == payload
            assert archive.getmember(f'{timestamp}/testdb/messages.bson').size == 0
            assert archive.extractfile(f'{timestamp}/testdb/messages.metadata.json').read() == b'{}'

    async def test_failed_dump_does_not_publish_or_leak_uri(self, tmp_path):
        task = _make_task()
        task._enabled = True
        cfg = _make_config(path=str(tmp_path))
        proc = _make_proc(returncode=1)
        proc.communicate.return_value = (b'', b'mongodb://private:secret@host')
        with (
            patch('nova_core.tasks.db_backup.config', cfg),
            patch('asyncio.create_subprocess_exec', return_value=proc),
            patch('nova_core.tasks.db_backup._cleanup_old_backups') as cleanup,
            pytest.raises(RuntimeError, match=r'^mongodump exited with code 1$'),
        ):
            await task.run()
        cleanup.assert_not_called()
        assert not list(tmp_path.iterdir())

    @pytest.mark.parametrize('failure', ['empty', 'compression', 'corrupt', 'missing member'])
    @freeze_time('2026-12-23 22:00:00')
    async def test_failure_preserves_previous_backup(self, tmp_path, failure):
        task = _make_task()
        task._enabled = True
        cfg = _make_config(path=str(tmp_path))
        previous = tmp_path / '2026-12-23_220000.tar.bz2'
        previous.write_bytes(b'original')

        async def dump(*args, **kwargs):
            output = Path(next(arg.removeprefix('--out=') for arg in args if arg.startswith('--out='))) / 'testdb'
            output.mkdir(parents=True)
            (output / 'global_config.bson').write_bytes(b'' if failure == 'empty' else BSON.encode({'version': '2.5.5'}))
            return _make_proc()

        original_add = tarfile.TarFile.add

        def add(archive, *args, **kwargs):
            if failure == 'compression':
                raise OSError('disk full')
            if failure == 'corrupt':
                archive.fileobj.write(b'invalid header' * 50)
            elif failure != 'missing member':
                original_add(archive, *args, **kwargs)

        with (
            patch('nova_core.tasks.db_backup.config', cfg),
            patch('asyncio.create_subprocess_exec', side_effect=dump),
            patch.object(tarfile.TarFile, 'add', add),
            patch('nova_core.tasks.db_backup._cleanup_old_backups') as cleanup,
            pytest.raises((ValueError, OSError, tarfile.ReadError)),
        ):
            await task.run()
        cleanup.assert_not_called()
        assert list(tmp_path.iterdir()) == [previous]
        assert previous.read_bytes() == b'original'


# --- _cleanup_old_backups ---


class TestCleanupOldBackups:
    def test_removes_files_older_than_retention(self, tmp_path):
        old_file = tmp_path / '2025-01-01_030000.tar.bz2'
        old_file.touch()
        # set mtime to 200 days ago
        old_mtime = time.time() - (200 * 86400)
        os.utime(old_file, (old_mtime, old_mtime))

        _cleanup_old_backups(str(tmp_path))

        assert not old_file.exists()

    def test_keeps_recent_files(self, tmp_path):
        recent_file = tmp_path / '2026-03-10_030000.tar.bz2'
        recent_file.touch()
        # mtime defaults to now - well within retention

        _cleanup_old_backups(str(tmp_path))

        assert recent_file.exists()

    def test_ignores_non_bz2_files(self, tmp_path):
        old_dir = tmp_path / '2025-01-01_030000'
        old_dir.mkdir()
        old_txt = tmp_path / 'notes.txt'
        old_txt.touch()
        old_mtime = time.time() - (200 * 86400)
        os.utime(old_txt, (old_mtime, old_mtime))

        _cleanup_old_backups(str(tmp_path))

        # directory and txt not removed
        assert old_dir.exists()
        assert old_txt.exists()

    def test_removes_only_old_files_when_mixed(self, tmp_path):
        old_file = tmp_path / '2025-01-01_030000.tar.bz2'
        old_file.touch()
        old_mtime = time.time() - (200 * 86400)
        os.utime(old_file, (old_mtime, old_mtime))

        recent_file = tmp_path / '2026-03-10_030000.tar.bz2'
        recent_file.touch()

        _cleanup_old_backups(str(tmp_path))

        assert not old_file.exists()
        assert recent_file.exists()

    def test_keeps_last_nonempty_fallback_across_gap(self, tmp_path):
        for index in range(3):
            archive = tmp_path / f'{index}.tar.bz2'
            archive.write_bytes(b'previous')
            old = time.time() - (200 - index) * 86400
            os.utime(archive, (old, old))
        (tmp_path / 'failed.tar.bz2').touch()
        (tmp_path / 'new.tar.bz2').write_bytes(b'new')
        _cleanup_old_backups(str(tmp_path))
        assert sorted(file.name for file in tmp_path.iterdir()) == ['2.tar.bz2', 'failed.tar.bz2', 'new.tar.bz2']
