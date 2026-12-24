# SPDX-License-Identifier: Apache-2.0
"""nova_core.tasks.gregorian | reconcile local calendar boundaries and annual posts."""

from datetime import UTC, datetime, timedelta

import discord
import structlog

from nova_core.client.calendar import format_year_line, get_next_year, gregorian_span
from nova_core.client.core import bot, config
from nova_core.client.personality import render
from nova_core.client.years import _get_repo
from nova_core.config import GuildConfig
from nova_core.tasks.base import BaseTask


logger = structlog.stdlib.get_logger(__name__)


async def reconcile(cfg: GuildConfig):
    calendar = cfg.gregorian
    if not calendar:
        return
    year = datetime.now(calendar.zone).year
    span = gregorian_span(year, calendar.zone)
    repo = _get_repo()
    row = await repo.get(cfg.id, year)
    if not row or (row.start_time, row.end_time, row.duration) != (span.start_time, span.end_time, span.duration):
        await repo.upsert(cfg.id, year, span.start_time, span.end_time, span.duration)
    guild = bot.get_guild(cfg.id)
    state = await repo.rollover_state(cfg.id, year)

    async def post(kind, destination, content, mentions):
        key = f'{kind}_{destination}'
        if state.get(key):
            return
        channel = guild.get_channel_or_thread(destination)
        if key in state:
            # a crash between send and acknowledgement leaves a pending receipt
            async for message in channel.history(after=datetime.fromtimestamp(span.start_time, UTC), limit=None, oldest_first=True):
                if message.author.id == bot.user.id and not message.webhook_id and message.content == content:
                    await repo.record_rollover(cfg.id, year, key, message.id)
                    return
        else:
            await repo.record_rollover(cfg.id, year, key, 0)
        if config.guilds.get(cfg.id) is not cfg:
            return
        message = await channel.send(content, allowed_mentions=mentions)
        await repo.record_rollover(cfg.id, year, key, message.id)
        state[key] = message.id

    voice = guild.get_channel_or_thread(cfg.channels.year_vc)
    name = f'Current Year: {year} AD'
    if config.guilds.get(cfg.id) is not cfg:
        return
    if voice and voice.name != name:
        try:
            await voice.edit(name=name)
        except discord.HTTPException:
            logger.exception(f'[{cfg!s}] annual voice rename failed')
    if year <= calendar.initial_year:
        return
    for channel_id in dict.fromkeys(cfg.channels.lore_channels):
        try:
            await post('marker', channel_id, format_year_line(year, gregorian=True), discord.AllowedMentions.none())
        except Exception:
            logger.exception(f'[{cfg!s}] annual marker failed in channel {channel_id}')
    role = cfg.roles.announcements
    announced = any(key.startswith('announcement_') and message for key, message in state.items())
    if role and cfg.channels.announcements and not announced:
        content = render(cfg.id, 'new_year', role=f'<@&{role}>', year=str(year))
        await post('announcement', cfg.channels.announcements, content, discord.AllowedMentions(everyone=False, users=False, roles=[discord.Object(id=role)]))


class GregorianYearTask(BaseTask):
    name = 'GregorianYear'
    interval = None
    run_immediately = True

    async def on_start(self):
        await config.wait_for_load()
        await bot.wait_until_ready()

    async def next_run(self):
        deadlines = [get_next_year(gid) for gid, cfg in config.guilds.items() if cfg.gregorian and gid in config.valid_guilds and gid in config.authorized_guilds]
        return min([datetime.now(UTC) + timedelta(minutes=5), *deadlines])

    async def run(self):
        for gid, cfg in list(config.guilds.items()):
            if cfg.gregorian and gid in config.valid_guilds and gid in config.authorized_guilds:
                try:
                    await reconcile(cfg)
                except Exception:
                    logger.exception(f'[{cfg!s}] calendar reconciliation failed')


gregorian_task = GregorianYearTask()
