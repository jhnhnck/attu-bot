# SPDX-License-Identifier: Apache-2.0
"""nova_core.client.menus | build guild command trees and verify them before removing global copies."""

import asyncio
from copy import copy

import discord

from nova_core.client.core import bot, config
from nova_core.config import NovaConfig


def _clone(command, guild_id: int, parent=None):
    # pycord's group.copy() shares children and their parent pointers
    clone = copy(command)
    clone.guild_ids = [guild_id]
    clone.id = None
    clone.parent = parent
    if isinstance(command, discord.SlashCommandGroup):
        clone.subcommands = [_clone(child, guild_id, clone) for child in command.subcommands]
    return clone


def _reminder_menu(template, guild_id):
    group = _clone(template, guild_id)
    group.description = 'manage calendar reminders'
    for child in group.subcommands:
        if child.name == 'add':
            child.description = 'set a reminder for a calendar date'
            child.options = [copy(option) for option in child.options]
            for option in child.options:
                if option.name == 'year':
                    option.description = 'choose a year (AD)'
                    option.max_value = 9999
                elif option.name == 'day':
                    option.description = 'choose a day of the month (1-31)'
                    option.max_value = 31
    return group


def guild_commands(templates: list, cfg: NovaConfig, guild_id: int) -> list:
    primary = cfg.get_guild_by_role('primary')
    full = primary is not None and primary.id == guild_id
    year_lookup = cfg.guild(guild_id).year_lookup
    commands = []
    for template in templates:
        if template.name == 'ping':
            continue
        if template.name == 'wiki':
            from nova_core.wiki import site

            settings = site(guild_id)
            if settings:
                group = _clone(template, guild_id)
                if not settings.credentials:
                    group.description = 'search the wiki'
                    group.subcommands = [child for child in group.subcommands if child.name in {'lookup', 'random'}]
                commands.append(group)
            continue
        if template.name in {'egg', 'eggs'} and not cfg.eggs_enabled(guild_id):
            continue
        if not full and template.name == 'stars' and cfg.guild(guild_id).ccboard.enabled:
            group = _clone(template, guild_id)
            group.subcommands = [child for child in group.subcommands if child.name in {'random', 'lost', 'leaderboard', 'blame'}]
            commands.append(group)
        elif template.name == 'remind' and cfg.guild(guild_id).gregorian:
            group = _reminder_menu(template, guild_id)
            commands.append(group)
        elif template.name == 'year':
            if not (year_lookup if year_lookup is not None else full):
                continue
            group = _clone(template, guild_id)
            if not full:
                group.subcommands = [child for child in group.subcommands if child.name == 'check' or (cfg.guild(guild_id).gregorian and child.name == 'search')]
            commands.append(group)
        elif full:
            commands.append(_clone(template, guild_id))
    return commands


def _tree(rows: list[dict]) -> list:
    return sorted((row['name'], _tree([child for child in row.get('options', []) if child.get('type') in (1, 2)])) for row in rows)


class CommandMenus:
    def __init__(self, client: discord.Bot, cfg: NovaConfig):
        self.client = client
        self.config = cfg
        self.lock = asyncio.Lock()
        self.templates: list = []
        self.applied: dict[int | None, list[dict]] = {}

    async def connect(self) -> None:
        """upsert only /ping until all extension and feature registrations are known."""
        async with self.lock:
            if None in self.applied:
                return
            ping = next(cmd for cmd in self.client.pending_application_commands if cmd.name == 'ping')
            row = await self.client.http.upsert_global_command(self.client.user.id, ping.to_dict())
            ping.id = row['id']
            self.client.all_commands[ping.id] = ping

    async def _publish(self, guild_id: int | None, commands: list) -> None:
        payload = [cmd.to_dict() for cmd in commands]
        if self.applied.get(guild_id) == payload:
            return
        # a lost response may still have changed Discord, so retry even after a local revert
        self.applied.pop(guild_id, None)
        client = self.client
        if guild_id is None:
            rows = await client.http.bulk_upsert_global_commands(client.user.id, payload)
        else:
            rows = await client.http.bulk_upsert_guild_commands(client.user.id, guild_id, payload)
        if _tree(rows) != _tree(payload) or any(int(row.get('guild_id') or 0) != (guild_id or 0) for row in rows):
            raise RuntimeError('unexpected command registration response')
        ids = {row['name']: row['id'] for row in rows}
        scope = [guild_id] if guild_id else None
        for key, old in list(client.all_commands.items()):
            if old.guild_ids == scope:
                del client.all_commands[key]
        pending = client.pending_application_commands
        pending[:] = [cmd for cmd in pending if cmd.guild_ids != scope]
        for cmd in commands:
            cmd.id = ids[cmd.name]
            client.all_commands[cmd.id] = cmd
            pending.append(cmd)
        self.applied[guild_id] = payload

    async def sync(self) -> None:
        async with self.lock:
            primary = self.config.get_guild_by_role('primary')
            if primary is None or primary.id not in self.config.valid_guilds:
                raise RuntimeError('primary guild unavailable for command sync')
            if not self.templates:
                self.templates = list(self.client.pending_application_commands)
            names = {cmd.name for cmd in self.templates}
            if len(names) != len(self.templates) or not {'ping', 'year', 'stars'} <= names:
                raise RuntimeError('incomplete or duplicate application commands')
            guilds = self.config.authorized_guilds
            if not guilds.issubset(self.config.valid_guilds):
                raise RuntimeError('guild configuration unavailable for command sync')
            # sync guilds first. pycord sync_commands() would replace the global tree first
            for guild_id in sorted(guilds, key=lambda gid: gid != primary.id):
                await self._publish(guild_id, guild_commands(self.templates, self.config, guild_id))
            await self._publish(None, [cmd for cmd in self.templates if cmd.name == 'ping'])


menus = CommandMenus(bot, config)
