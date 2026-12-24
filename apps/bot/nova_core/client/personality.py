# SPDX-License-Identifier: Apache-2.0
"""nova_core.client.personality | render messages using current guild settings."""

from attu_models.personalities import templates
from nova_core.client.core import config
from nova_core.client.embeds import ui_emoji


def render(guild_id: int, key: str, **values: str) -> str:
    cfg = config.guild(guild_id)
    primary = config.get_guild_by_role('primary')
    profile = cfg.profile or ('attu' if primary and guild_id == primary.id else 'default')
    template = templates(profile, cfg.messages)[key]
    if key == 'welcome' and profile == 'attu' and key not in cfg.messages and cfg.profile is None:
        template = config.bot.welcome_message.replace('{mention}', '{user}')
    for name in ('rockball', 'rockball_player', 'tieteran_wave'):
        if '{' + name + '}' in template:
            values[name] = ui_emoji(name)
    return template.format(**values)
