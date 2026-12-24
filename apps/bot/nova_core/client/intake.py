# SPDX-License-Identifier: Apache-2.0
"""nova_core.client.intake | evaluate current guild policy before reading or storing messages."""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord

from nova_core.client import retention
from nova_core.client.core import bot, config


if TYPE_CHECKING:
    from attu_models import MessageDocument
    from nova_core.ccboard.documents import BoardEntryDocument


def enabled(guild_id: int) -> bool:
    if guild_id not in config.authorized_guilds or guild_id not in config.valid_guilds:
        return False
    cfg = config.guilds.get(guild_id)
    if cfg is None:
        return False
    if cfg.intake is not None:
        return cfg.intake.enabled
    primary = config.get_guild_by_role('primary')
    return primary is not None and primary.id == guild_id


def allows_channel(guild_id: int, channel: object) -> bool:
    if not enabled(guild_id) or not isinstance(channel, (discord.TextChannel, discord.Thread)):
        return False
    guild = channel.guild
    if guild.id != guild_id or guild.me is None or guild.unavailable:
        return False
    cfg = config.guild(guild_id)
    ids = {channel.id}
    if isinstance(channel, discord.Thread):
        if channel.parent is None or channel.parent.guild.id != guild_id:
            return False
        ids.add(channel.parent_id)
    if cfg.channels.logs in ids or (cfg.intake and any(str(item) in cfg.intake.excluded for item in ids)):
        return False
    access = channel.permissions_for(guild.me)
    if isinstance(channel, discord.Thread) and channel.is_private() and not access.manage_threads and channel.me is None and not any(member.id == guild.me.id for member in channel.members):
        return False
    return access.view_channel and access.read_message_history


def allows_id(guild_id: int, channel_id: int) -> bool:
    return allows_channel(guild_id, bot.get_channel(channel_id))


def allows_message(guild_id: int, message: discord.Message) -> bool:
    if message.guild is None or message.guild.id != guild_id or not allows_channel(guild_id, message.channel):
        return False
    before = retention.cutoff(guild_id)
    if before and int(message.created_at.timestamp()) < before:
        return False
    ref = message.reference
    if ref is None:
        return not message.snapshots
    if ref.guild_id not in (None, guild_id) or not ref.channel_id:
        return False
    if ref.channel_id == message.channel.id:
        return True
    return ref.guild_id == guild_id and allows_id(guild_id, ref.channel_id)


def public_source(guild_id: int, channel_id: int) -> bool:
    """only relay sources still visible to everyone, regardless of destination permissions."""
    channel = bot.get_channel(channel_id)
    if not allows_channel(guild_id, channel):
        return False
    if isinstance(channel, discord.Thread) and channel.is_private():
        return False
    return channel.permissions_for(channel.guild.default_role).view_channel


def allows_snapshot(guild_id: int, snapshot: MessageDocument) -> bool:
    # historical forwards have no verifiable origin in the stored document
    return snapshot.guild_id == guild_id and snapshot.public and not snapshot.content.forwarded and public_source(guild_id, snapshot.channel_id)


def allows_entry(guild_id: int, entry: BoardEntryDocument) -> bool:
    return guild_id == entry.guild_id and entry.channel_id == entry.snapshot.channel_id and allows_snapshot(guild_id, entry.snapshot) and (entry.reply_snapshot is None or allows_snapshot(guild_id, entry.reply_snapshot))
