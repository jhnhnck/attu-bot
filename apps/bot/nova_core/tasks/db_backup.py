# SPDX-License-Identifier: Apache-2.0
"""nova_core.tasks.db_backup | database backup task."""

import asyncio
import bz2
import shutil
import tarfile
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import structlog

from nova_core.client.core import config
from nova_core.tasks.base import BaseTask


logger = structlog.stdlib.get_logger(__name__)

_RETENTION_DAYS = 90


def _next_daily_at(time_str: str) -> datetime:
    """return the next datetime matching the given HH:MM time string.

    if that moment is in the past (or less than 60 seconds away), advances by one day
    so the task doesn't fire immediately on startup.
    """
    h, m = (int(x) for x in time_str.split(':'))

    now = datetime.now().astimezone()
    candidate = now.replace(hour=h, minute=m, second=0, microsecond=0)

    # if we're already past (or within 60s), run tomorrow
    if (candidate - now).total_seconds() < 60:
        candidate += timedelta(days=1)

    return candidate


def _verify_archive(path: Path, expected: dict[str, int]) -> None:
    """read through the bzip2 checksum and compare all dumped file sizes."""
    with bz2.open(path, 'rb') as stream:
        with tarfile.open(fileobj=stream, mode='r|') as archive:
            actual = {member.name: member.size for member in archive if member.isfile()}
        while stream.read(1024 * 1024):
            pass
    if actual != expected:
        raise ValueError('backup archive does not match the dump')


def _publish_archive(dump_dir: Path, database: str, destination: Path) -> int:
    """publish only a complete archive on the destination filesystem."""
    files = {file.relative_to(dump_dir.parent).as_posix(): file.stat().st_size for file in dump_dir.rglob('*') if file.is_file()}
    if not files.get(f'{dump_dir.name}/{database}/global_config.bson'):
        raise ValueError('database dump has no system configuration data')

    with tempfile.TemporaryDirectory(dir=destination.parent) as staging:
        candidate = Path(staging) / destination.name
        with tarfile.open(candidate, 'w:bz2') as archive:
            archive.add(dump_dir, arcname=dump_dir.name)
        _verify_archive(candidate, files)
        size = candidate.stat().st_size
        candidate.chmod(0o600)
        candidate.replace(destination)
        return size


class DatabaseBackupTask(BaseTask):
    """daily task that runs mongodump and writes a full database backup to disk.

    disabled (no-op) when config.backup.path is empty or mongodump is not found.
    """

    name: str = 'DatabaseBackupTask'
    interval: timedelta | None = None  # dynamic scheduling via next_run()

    def __init__(self):
        self._enabled: bool = False

    async def on_start(self) -> None:
        await config.wait_for_init()

        backup_path = config.backup.path
        if not backup_path:
            logger.info('backup path not configured; database backup task disabled')
            return

        if not shutil.which('mongodump'):
            logger.warning('mongodump not found in PATH; database backup task disabled')
            return

        self._enabled = True
        logger.info(f'database backup task enabled: path={backup_path} time={config.backup.time}')

    async def next_run(self) -> datetime | None:
        if not self._enabled:
            # return a far-future datetime to keep the loop alive but effectively idle
            return datetime.now().astimezone() + timedelta(days=365)

        return _next_daily_at(config.backup.time)

    async def run(self) -> None:
        if not self._enabled:
            return

        backup_cfg = config.backup
        db_cfg = config.database

        timestamp = datetime.now().astimezone().strftime('%Y-%m-%d_%H%M%S')
        archive_path = Path(backup_cfg.path) / f'{timestamp}.tar.bz2'

        logger.info(f'starting database backup to {archive_path}')

        with tempfile.TemporaryDirectory() as tmp_dir:
            dump_dir = Path(tmp_dir) / timestamp

            dump_proc = await asyncio.create_subprocess_exec(
                'mongodump',
                f'--uri={db_cfg.url}',
                f'--db={db_cfg.name}',
                f'--out={dump_dir}',
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )

            await dump_proc.communicate()
            if dump_proc.returncode != 0:
                # mongodump diagnostics can include the connection string
                raise RuntimeError(f'mongodump exited with code {dump_proc.returncode}')

            size = await asyncio.to_thread(_publish_archive, dump_dir, db_cfg.name, archive_path)

        logger.info(f'database backup verified and published at {archive_path} ({size} bytes)')
        _cleanup_old_backups(backup_cfg.path)


def _cleanup_old_backups(backup_path: str) -> None:
    """remove .tar.bz2 backup files older than _RETENTION_DAYS days."""
    cutoff = datetime.now().astimezone() - timedelta(days=_RETENTION_DAYS)
    removed = 0
    # keep a fallback across long gaps in successful backups
    archives = sorted(Path(backup_path).glob('*.tar.bz2'), key=lambda path: path.stat().st_mtime, reverse=True)
    nonempty = 0
    for f in archives:
        if f.stat().st_size:
            nonempty += 1
            if nonempty <= 2:
                continue
        mtime = datetime.fromtimestamp(f.stat().st_mtime).astimezone()
        if mtime < cutoff:
            f.unlink()
            logger.info(f'removed old backup: {f.name}')
            removed += 1
    if removed:
        logger.info(f'cleanup: removed {removed} backup(s) older than {_RETENTION_DAYS} days')


# singleton instance for registration
db_backup_task = DatabaseBackupTask()
