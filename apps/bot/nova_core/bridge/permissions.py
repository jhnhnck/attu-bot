# SPDX-License-Identifier: Apache-2.0
"""nova_core.bridge.permissions | inspect effective guild permissions without changing Discord state."""

from collections import Counter
from typing import Any

import discord

from attu_models.permissions import PermissionTargets
from nova_core.config import GuildConfig


# pycord 2.8.1 exposes manage_emojis but has no accessor for CREATE_GUILD_EXPRESSIONS
_CREATE_GUILD_EXPRESSIONS = 1 << 43


def configured_targets(cfg: GuildConfig, *, primary: bool, emoji_host: bool) -> PermissionTargets:
    channels = cfg.channels
    roles = cfg.roles

    def target(value: int) -> str | None:
        return str(value) if value else None

    return PermissionTargets(
        guild_id=str(cfg.id),
        welcome=target(channels.general),
        logs=target(channels.logs),
        announcements=target(channels.announcements),
        announcement_role=target(roles.announcements),
        year_vc=target(channels.year_vc),
        markers=[str(value) for value in channels.lore_channels],
        search=[str(value) for value in [channels.meta_chat, *channels.canon_channels] if value],
        year_links=target(channels.year_links),
        activity=target(channels.activity),
        eggs=target(channels.eggs) if primary and cfg.eggs is not False else None,
        ccboard=target(cfg.ccboard.channel_id) if cfg.ccboard.enabled else None,
        starboard=target(cfg.starboard.channel_id) if primary and cfg.starboard.enabled and not cfg.ccboard.enabled else None,
        bot_color=target(roles.bot_color),
        excluded=cfg.intake.excluded if cfg.intake else [],
        emoji_host=emoji_host,
        rotate_icon=primary if cfg.rotate_icon is None else cfg.rotate_icon,
        rotate_logo_emoji=primary if cfg.rotate_logo_emoji is None else cfg.rotate_logo_emoji,
    )


class GuildAudit:
    def __init__(self, guild: discord.Guild, targets: PermissionTargets):
        self.guild = guild
        self.targets = targets
        self.checks: list[dict[str, str]] = []
        self.channels = {str(channel.id): channel for channel in guild.channels} if not guild.unavailable else {}
        self.counts = Counter[str]({'pass': 0, 'missing': 0, 'unknown': 0, 'skipped': 0})

    def record(self, feature: str, target: str, status: str, detail: str) -> None:
        self.checks.append({'feature': feature, 'target_id': target, 'status': status, 'detail': detail})
        self.counts[status] += 1

    def report(self) -> dict[str, Any]:
        return {'guild_id': self.targets.guild_id, 'ok': not (self.counts['missing'] or self.counts['unknown']), 'counts': dict(self.counts), 'checks': self.checks}

    def require(self, feature: str, target: str, permissions: discord.Permissions, *names: str) -> None:
        missing = [name for name in names if not getattr(permissions, name)]
        self.record(feature, target, 'missing' if missing else 'pass', f'grant {", ".join(missing)}' if missing else ', '.join(names))

    def channel(self, feature: str, target: str | None, *names: str) -> None:
        if not target:
            self.record(feature, self.targets.guild_id, 'skipped', 'disabled or unconfigured')
            return
        channel = self.channels.get(target)
        if channel is None or channel.guild.id != self.guild.id:
            self.record(feature, target, 'unknown', 'check channel ID, guild and bot visibility')
            return
        thread = isinstance(channel, discord.Thread)
        if thread and (channel.parent is None or str(channel.parent_id) not in self.channels):
            self.record(feature, target, 'unknown', 'thread parent unavailable')
            return
        text_target = isinstance(channel, discord.TextChannel) or (thread and feature not in {'eggs', 'welcome', 'moderation'})
        valid = isinstance(channel, discord.VoiceChannel) if feature == 'year voice' else text_target
        if not valid:
            self.record(feature, target, 'missing', 'choose a compatible channel type')
            return
        source = self.channels[str(channel.parent_id)] if thread else channel
        permissions = source.permissions_for(self.guild.me)
        if thread:
            if channel.is_private() and channel.me is None and not permissions.manage_threads and not any(member.id == self.guild.me.id for member in channel.members):
                self.record(feature, target, 'unknown', 'verify private thread membership')
                return
            if 'send_messages' in names and channel.archived and channel.locked and not permissions.manage_threads:
                self.record(feature, target, 'missing', 'unlock the archived thread before sending')
                return
            names = tuple('send_messages_in_threads' if name == 'send_messages' else name for name in names)
        self.require(feature, target, permissions, 'view_channel', *names)
        if feature == 'moderation' and channel.permissions_for(self.guild.default_role).view_channel:
            self.record(feature, target, 'missing', 'restrict log visibility for @everyone')

    def roles(self) -> None:
        targets = self.targets
        member = self.guild.me
        if targets.bot_color:
            role = self.guild.get_role(int(targets.bot_color))
            if role is None:
                self.record('role color', targets.bot_color, 'unknown', 'check role ID and guild')
            elif role.managed or role.is_default() or role >= member.top_role:
                self.record('role color', targets.bot_color, 'missing', 'choose an editable role below the bot')
            else:
                self.require('role color', targets.bot_color, member.guild_permissions, 'manage_roles')
        if targets.announcement_role:
            role = self.guild.get_role(int(targets.announcement_role))
            if role is None or role.is_default() or not targets.announcements:
                self.record('announcement ping', targets.announcement_role, 'missing', 'check role and announcement channel')
            elif not role.mentionable:
                self.channel('announcement ping', targets.announcements, 'mention_everyone')
            else:
                self.record('announcement ping', targets.announcement_role, 'pass', 'role is mentionable')

    def destinations(self) -> None:
        t = self.targets
        self.channel('welcome', t.welcome, 'send_messages')
        self.channel('moderation', t.logs, 'send_messages', 'embed_links', 'read_message_history')
        self.channel('announcement', t.announcements, 'send_messages', 'read_message_history')
        self.channel('year voice', t.year_vc, 'manage_channels')
        self.channel('year links', t.year_links, 'read_message_history', 'send_messages')
        self.channel('wiki reactions', t.activity, 'read_message_history', 'add_reactions', 'external_emojis')
        self.channel('ccboard', t.ccboard, 'read_message_history', 'send_messages', 'embed_links', 'attach_files')
        self.channel('starboard', t.starboard, 'read_message_history', 'send_messages', 'embed_links')
        if t.eggs:
            self.channel('eggs', t.eggs, 'send_messages', 'create_public_threads', 'send_messages_in_threads', 'read_message_history', 'manage_messages', *(() if t.emoji_host else ('external_emojis',)))
        else:
            self.record('eggs', t.guild_id, 'skipped', 'disabled or unconfigured')
        for marker in t.markers:
            self.channel('marker', marker, 'read_message_history', 'send_messages')
        for source in t.search:
            self.channel('year search', source, 'read_message_history')
        for active, feature, permission in (
            (t.logs, 'audit attribution', 'view_audit_log'),
            (t.rotate_icon, 'server icon', 'manage_guild'),
            (t.rotate_logo_emoji, 'logo emoji', 'manage_emojis'),
        ):
            if active:
                self.require(feature, t.guild_id, self.guild.me.guild_permissions, permission)
        if t.emoji_host:
            permissions = self.guild.me.guild_permissions
            allowed = permissions.administrator or bool(permissions.value & _CREATE_GUILD_EXPRESSIONS)
            self.record('emoji hosting', t.guild_id, 'pass' if allowed else 'missing', 'Create Expressions' if allowed else 'grant Create Expressions')
        self.roles()

    def sources(self) -> None:
        t = self.targets
        excluded = set(t.excluded)
        if t.logs:
            excluded.add(t.logs)
        for target in sorted(excluded - self.channels.keys()):
            self.record('exclusion', target, 'unknown', 'check excluded channel ID and guild')
        for target, channel in self.channels.items():
            if not isinstance(channel, (discord.TextChannel, discord.Thread)):
                continue
            if target in excluded or (isinstance(channel, discord.Thread) and str(channel.parent_id) in excluded):
                self.record('history', target, 'skipped', 'excluded from storage')
                continue
            self.channel('history', target, 'read_message_history')
            if (t.ccboard or t.starboard) and target not in {t.ccboard, t.starboard}:
                self.channel('board reaction cleanup', target, 'manage_messages')


async def audit_permissions(guild: discord.Guild, targets: PermissionTargets, *, current_config: GuildConfig | None = None) -> dict[str, Any]:
    if str(guild.id) != targets.guild_id:
        raise ValueError('guild mismatch')
    audit = GuildAudit(guild, targets)
    if guild.unavailable or guild.me is None or not guild.channels:
        audit.record('inventory', targets.guild_id, 'unknown', 'guild, membership or channels unavailable')
        return audit.report()
    try:
        channels = await guild.fetch_channels()
    except (discord.InvalidData, discord.HTTPException):
        audit.record('inventory', targets.guild_id, 'unknown', 'channel inventory unavailable, using cached channels')
    else:
        if not channels:
            audit.record('inventory', targets.guild_id, 'unknown', 'empty channel inventory')
        audit.channels = {str(channel.id): channel for channel in channels}
    try:
        threads = await guild.active_threads()
    except discord.HTTPException:
        audit.record('inventory', targets.guild_id, 'unknown', 'active thread inventory unavailable')
        threads = guild.threads
    audit.channels.update({str(thread.id): thread for thread in threads})
    if current_config:
        if current_config.ccboard.enabled and not targets.ccboard:
            audit.record('ccboard', targets.guild_id, 'missing', 'configure the board channel')
        elif not current_config.ccboard.enabled and current_config.starboard.enabled and not targets.starboard:
            audit.record('starboard', targets.guild_id, 'missing', 'configure the board channel')
    audit.destinations()
    audit.sources()
    return audit.report()
