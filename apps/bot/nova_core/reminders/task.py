# SPDX-License-Identifier: Apache-2.0
"""nova_core.reminders.task | reminder task."""

from datetime import datetime, timedelta

import discord
import structlog

from nova_core.client.calendar import get_year_span
from nova_core.client.core import bot, config
from nova_core.client.embeds import make_embed
from nova_core.client.util import format_message_link, webhook_logging
from nova_core.config import UnauthorizedGuild
from nova_core.reminders.documents import ReminderDocument
from nova_core.reminders.repositories import ReminderRepository
from nova_core.tasks.base import BaseTask


logger = structlog.stdlib.get_logger(__name__)

# module-level repo singleton; wired by nova_core.reminders.init_repos()
_reminder_repo: ReminderRepository | None = None


def _get_repo() -> ReminderRepository:
    if _reminder_repo is None:
        raise RuntimeError('reminder repo not initialized')
    return _reminder_repo


# --- helpers ---


def format_attu_date(reminder: ReminderDocument) -> str:
    """format a reminder's target date as a human-readable haracalnde date string."""
    cfg = config.guilds.get(reminder.guild_id)
    if cfg and cfg.gregorian:
        return f'{reminder.attu_year:04}-{reminder.attu_month or 1:02}-{reminder.attu_day or 1:02} AD'
    if reminder.attu_month is None:
        return f'{reminder.attu_year} PC'
    if reminder.attu_day is None:
        return f'1-{reminder.attu_month} {reminder.attu_year} PC'
    return f'{reminder.attu_day}-{reminder.attu_month} {reminder.attu_year} PC'


async def compute_fire_time(reminder: ReminderDocument) -> datetime | None:
    """convert a reminder's haracalnde date to a real-world datetime.

    returns None if the fire time cannot be computed (paused or unauthorized guild).
    """
    try:
        cfg = config.guild(reminder.guild_id)
    except UnauthorizedGuild:
        return None

    if cfg.gregorian:
        month = 1 if reminder.attu_month is None else reminder.attu_month
        day = 1 if reminder.attu_day is None else reminder.attu_day
        try:
            target = datetime(reminder.attu_year, month, day, cfg.gregorian.reminder_hour, tzinfo=cfg.gregorian.zone)
        except (ValueError, OverflowError):
            target = None
        return target

    if cfg.epoch.paused:
        return None

    span = await get_year_span(reminder.attu_year, reminder.guild_id)
    if span.start_time <= 0 or span.end_time <= 0:
        return None

    if reminder.attu_month is None:
        # year-only: fire at start of the year (rollover)
        return datetime.fromtimestamp(span.start_time).astimezone()

    month = reminder.attu_month
    day = reminder.attu_day if reminder.attu_day is not None else 1
    haracalnde_pos = (month - 1) * 30 + (day - 1)

    span_seconds = span.end_time - span.start_time
    fire_ts = span.start_time + (haracalnde_pos / 360) * span_seconds
    return datetime.fromtimestamp(fire_ts).astimezone()


async def _deliver_reminder(reminder: ReminderDocument) -> None:
    """send the reminder notification in the original channel, falling back to meta_chat."""
    guild = bot.get_guild(reminder.guild_id)
    if guild is None:
        logger.warning(f'reminder {reminder.reminder_id}: guild {reminder.guild_id} not found')
        return

    channel = guild.get_channel_or_thread(reminder.channel_id)

    if channel is None:
        try:
            cfg = config.guild(reminder.guild_id)
            meta_id = cfg.channels.meta_chat
            if meta_id:
                channel = guild.get_channel_or_thread(meta_id)
        except UnauthorizedGuild:
            pass

    if channel is None:
        logger.warning(f'reminder {reminder.reminder_id}: no valid channel found for delivery')
        return

    date_str = format_attu_date(reminder)
    description = f'{date_str}\n> {reminder.note}' if reminder.note else date_str

    if reminder.message_id:
        jump_url = format_message_link(reminder.guild_id, reminder.channel_id, reminder.message_id)
        description += f'\n{jump_url}'

    embed = make_embed(title='Reminder', description=description)

    try:
        await channel.send(content=f'<@{reminder.user_id}>', embed=embed)
    except discord.HTTPException:
        logger.exception(f'reminder {reminder.reminder_id}: failed to send')


# --- task ---


class ReminderTask(BaseTask):
    """wakes up at the exact time of the next pending reminder and delivers it.

    uses dynamic scheduling via next_run() - sleeps until the earliest fire time
    across all unfired reminders rather than polling on a fixed interval.
    """

    name: str = 'ReminderCheck'
    interval = None

    async def on_start(self) -> None:
        await config.wait_for_load()
        await bot.wait_until_ready()

    async def next_run(self) -> datetime | None:
        """return the earliest real-world fire time across all unfired reminders."""
        repo = _get_repo()
        reminders = await repo.list_all_unfired()

        if not reminders:
            return datetime.now().astimezone() + timedelta(minutes=30)

        earliest: datetime | None = None
        now = datetime.now().astimezone()

        for reminder in reminders:
            fire_dt = await compute_fire_time(reminder)
            if fire_dt is None:
                continue

            # overdue - fire ASAP
            if fire_dt <= now:
                return now

            if earliest is None or fire_dt < earliest:
                earliest = fire_dt

        if earliest is None:
            # all reminders belong to paused/unauthorized guilds
            return datetime.now().astimezone() + timedelta(minutes=30)

        return earliest

    @webhook_logging(scope=logger)
    async def run(self) -> None:
        """fire any overdue reminders."""
        repo = _get_repo()
        reminders = await repo.list_all_unfired()
        now_ts = int(datetime.now().astimezone().timestamp())

        for reminder in reminders:
            fire_dt = await compute_fire_time(reminder)
            if fire_dt is None:
                continue
            if fire_dt.timestamp() <= now_ts:
                await _deliver_reminder(reminder)
                await repo.mark_fired(reminder.reminder_id, now_ts)
                logger.info(f'fired reminder {reminder.reminder_id} for user {reminder.user_id}')


reminder_task = ReminderTask()
