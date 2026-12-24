# SPDX-License-Identifier: Apache-2.0
"""nova_core.tasks.logo_update | logo update task."""

import asyncio
import colorsys
from datetime import datetime, timedelta
from random import random

import discord
import structlog

from nova_core.client.calendar import get_year_span, get_year_status
from nova_core.client.core import bot, config
from nova_core.client.logo import generate_png
from nova_core.client.util import webhook_logging
from nova_core.tasks.base import BaseTask


logger = structlog.stdlib.get_logger(__name__)


class LogoUpdateTask(BaseTask):
    """recurring task to keep the logo in sync with theme settings.

    runs on a fixed 10-minute interval. color is derived from HSL values stored in theme config.
    """

    name: str = 'LogoUpdateEvent'
    interval: timedelta | None = timedelta(minutes=10)

    async def on_start(self) -> None:
        await config.wait_for_load()
        await bot.wait_until_ready()
        await asyncio.sleep(10 * 60)  # don't start immediately

    async def _update_guild(self, guild, guild_icon: bytes, computed_color: str, *, primary: bool = True) -> None:
        """update guild icon, emoji, and bot_color role; each step is independent."""
        cfg = config.primary() if primary else config.guild(guild.id)
        if cfg.rotate_icon is True or (primary and cfg.rotate_icon is not False):
            try:
                await guild.edit(icon=guild_icon, reason='logo update task')
            except Exception:
                logger.exception('logo update: failed to update guild icon')

        if cfg.rotate_logo_emoji is True or (primary and cfg.rotate_logo_emoji is not False):
            emoji_name = guild.name.replace(' ', '_').lower()
            try:
                for emoji in guild.emojis:
                    if emoji_name == emoji.name:
                        logger.debug(f'clearing old emoji "{emoji.name}"')
                        await emoji.delete()
                        break
                await guild.create_custom_emoji(name=emoji_name, image=guild_icon, reason='logo update task')
            except Exception:
                logger.exception('logo update: failed to update guild emoji')

        role_id = cfg.roles.bot_color
        if role_id:
            role = guild.get_role(role_id)
            if role is not None:
                try:
                    await role.edit(color=discord.Color(int(computed_color.lstrip('#'), 16)), reason='logo update task')
                    logger.debug(f'updated bot_color role {role.name} to {computed_color}')
                except Exception:
                    logger.exception('logo update: failed to update bot_color role')

    @webhook_logging(scope=logger)
    async def run(self) -> None:
        """update the bot and guild icons based on theme rotation."""
        theme = config.theme
        epoch = config.primary().epoch

        if not epoch.paused:
            _, current_year = get_year_status()
            year_span = await get_year_span(current_year)
            elapsed_minutes = (datetime.now().astimezone() - datetime.fromtimestamp(year_span.start_time).astimezone()).total_seconds() // 60
            new_rotation = round(elapsed_minutes / (year_span.duration * 1440) * 360, 2)

        else:
            new_rotation = theme.rotation + (random() * theme.max_rate)

        logger.info(f'changing icon rotation from {theme.rotation} to {new_rotation}')

        hue = (new_rotation % 360) / 360.0
        r, g, b = colorsys.hls_to_rgb(hue, config.theme.lightness, config.theme.saturation)
        computed_color = f'#{round(r * 255):02x}{round(g * 255):02x}{round(b * 255):02x}'

        bot_avatar = await generate_png(new_rotation, computed_color, theme.logo_rings, theme.logo_planet)
        guild_icon = await generate_png(new_rotation, theme.guild_color, theme.logo_rings, theme.logo_planet)

        primary = config.get_guild_by_role('primary')
        if primary is None:
            logger.warning('logo update: no primary guild configured; skipping guild icon update')
        else:
            guild = bot.get_guild(primary.id) or await bot.fetch_guild(primary.id)
            await self._update_guild(guild, guild_icon, computed_color)

        for guild_id in list(config.valid_guilds):
            if guild_id not in config.authorized_guilds or (primary and guild_id == primary.id):
                continue
            guild = bot.get_guild(guild_id)
            if guild:
                await self._update_guild(guild, guild_icon, computed_color, primary=False)

        try:
            await bot.user.edit(avatar=bot_avatar)
        except Exception:
            logger.exception('logo update: failed to update bot avatar')

        # store new rotation and computed hex (keeps web ui and util.py in sync)
        config.theme.rotation = new_rotation % 360
        config.theme.bot_color = computed_color
        await config.theme.save()


# singleton instance for registration
logo_update_task = LogoUpdateTask()
