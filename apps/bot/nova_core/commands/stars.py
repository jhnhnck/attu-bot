# SPDX-License-Identifier: Apache-2.0
"""nova_core.commands.stars | stars commands."""

from contextlib import suppress
from typing import cast

import discord
import structlog
from discord import ApplicationCommand, ApplicationContext, Bot, SlashCommandGroup

from nova_core.client import intake
from nova_core.client.core import config
from nova_core.client.embeds import ui_emoji
from nova_core.client.util import format_message_link, theme_color


logger = structlog.stdlib.get_logger(__name__)

_PAGE_SIZE = 10

stars_group = SlashCommandGroup('stars', description='starboard browsing and leaderboards')
leaderboard_group = stars_group.create_subgroup('leaderboard', 'starboard rankings')


def _get_entry_repo():
    from nova_core.ccboard import _entry_repo

    if _entry_repo is None:
        raise RuntimeError('ccboard entry repo not initialized')
    return _entry_repo


def _get_cc_reaction_repo():
    from nova_core.ccboard import _reaction_repo

    if _reaction_repo is None:
        raise RuntimeError('ccboard reaction repo not initialized')
    return _reaction_repo


async def _show_ccboard_random(ctx: ApplicationContext, guild_id: int, guild_config, *, lost: bool) -> None:
    """ccboard path for /stars random and /stars lost - per-guild config gate."""
    from nova_core.ccboard.delivery import deliver, has_video

    try:
        entry_repo = _get_entry_repo()
    except RuntimeError:
        await ctx.respond("the ccboard isn't ready yet", ephemeral=True)
        return

    cc_cfg = guild_config.ccboard
    entry = await entry_repo.get_random(guild_id, posted=not lost)
    if entry is None or not intake.allows_entry(guild_id, entry):
        label = 'without a board post' if lost else 'on the board'
        await ctx.respond(f'no messages found {label} {ui_emoji("rockball_player")}', ephemeral=True)
        return

    if has_video(entry):
        await ctx.defer()
        await deliver(entry, cc_cfg, ctx.guild, ctx.interaction.edit_original_response)
    else:
        await deliver(entry, cc_cfg, ctx.guild, ctx.respond)
    interaction = ctx.interaction
    if interaction is None:
        logger.warning('ccboard: could not store /stars display_message_id: missing interaction')
        return
    try:
        response_msg = await interaction.original_response()
        await entry_repo.append_display_message_id(entry.message_id, response_msg.id, channel_id=response_msg.channel.id)
    except Exception as err:
        logger.warning(f'ccboard: could not store /stars display_message_id: {err}')


async def _show_random_message(ctx: ApplicationContext, *, lost: bool = False) -> None:
    """select a tracked message by board link status."""
    guild_id = ctx.guild.id

    try:
        guild_config = config.guild(guild_id)
    except Exception:
        await ctx.respond("I couldn't load this server's config", ephemeral=True)
        return

    if not guild_config.ccboard.enabled:
        await ctx.respond('ccboard is disabled here', ephemeral=True)
        return
    await _show_ccboard_random(ctx, guild_id, guild_config, lost=lost)


@stars_group.command(name='random', description='show a random message posted to the board')
async def stars_random(ctx: ApplicationContext):
    await _show_random_message(ctx)


@stars_group.command(name='lost', description='show a random tracked message without a board post')
async def stars_lost(ctx: ApplicationContext):
    await _show_random_message(ctx, lost=True)


def _find_response(details: dict, error: str | None = None) -> str:
    prefix = f'<{details["link"]}>\n' if details.get('link') else ''
    if error:
        return prefix + error
    score = details['net']
    parts = [f'{score} point' if abs(score) == 1 else f'{score} points']
    for key, verb in (('add', 'added'), ('replace', 'updated'), ('remove', 'removed'), ('recount', 'rescored')):
        if count := details.get(key):
            parts.append(f'{verb} {count} vote{"s" if count != 1 else ""}')
    if details.get('strip_extras'):
        parts.append('multiple reactions found for one voter, counted one per account')
    if details.get('strip_invalid'):
        parts.append('ignored ineligible reactions')
    if details.get('partial'):
        parts.append('partial check, kept unverified votes')
    parts.append(details['status'])
    return prefix + ' · '.join(parts)


async def _publish_result(ctx: ApplicationContext, content: str, view: discord.ui.View | None = None) -> discord.WebhookMessage:
    # finish the private defer before sending a separate public followup
    await ctx.interaction.edit_original_response(content=content, allowed_mentions=discord.AllowedMentions.none())
    message = await ctx.respond(content, ephemeral=False, allowed_mentions=discord.AllowedMentions.none(), **({'view': view} if view else {}))
    with suppress(discord.NotFound):
        await ctx.interaction.delete_original_response()
    return cast('discord.WebhookMessage', message)


async def _find_ccboard(ctx: ApplicationContext, link: str) -> None:
    from nova_core.ccboard.reconcile import reconcile_link

    await ctx.defer(ephemeral=True)
    try:
        result = await reconcile_link(ctx.author, link, dry_run=False, refresh=True)
    except Exception:
        logger.exception(f'stars: find failed for guild {ctx.guild.id}')
        await ctx.respond("I couldn't finish checking that message", ephemeral=True)
        return
    channel_id = config.guild(ctx.guild.id).ccboard.channel_id
    private = bool(result.user_error or result.details.get('partial') or not intake.allows_id(ctx.guild.id, channel_id))
    content = _find_response(result.details, result.user_error)
    if private:
        await ctx.interaction.edit_original_response(content=content, allowed_mentions=discord.AllowedMentions.none())
        return
    await _publish_result(ctx, content)


@stars_group.command(name='find', description='find the board post, reconcile votes and queue a refresh (admin only)')
@discord.commands.option(name='message_link', required=True, description='paste the full discord link to the original, board post or stars display')
async def stars_find(ctx: ApplicationContext, message_link: str):
    from nova_core.ccboard.presentation import parse_jump_url

    parsed = parse_jump_url(message_link.strip())
    if parsed is None:
        await ctx.respond('that does not look like a discord message link', ephemeral=True)
        return

    _link_guild_id, channel_id, _message_id = parsed
    if _link_guild_id != ctx.guild.id:
        await ctx.respond('that message is from a different server', ephemeral=True)
        return

    try:
        guild_config = config.guild(ctx.guild.id)
    except Exception:
        logger.exception(f'stars: could not load guild config for {ctx.guild.id}')
        await ctx.respond("I couldn't load this server's config", ephemeral=True)
        return

    if not intake.allows_id(ctx.guild.id, channel_id):
        await ctx.respond('that channel is unavailable', ephemeral=True)
        return

    if not guild_config.ccboard.enabled:
        await ctx.respond('ccboard is disabled here', ephemeral=True)
        return
    await _find_ccboard(ctx, message_link)


@stars_group.command(name='blame', description='show tracked votes and where they were cast, ranked by value')
@discord.commands.option(name='message_link', required=True, description='paste the full discord link to the original, board post or stars display')
async def stars_blame(ctx: ApplicationContext, message_link: str):
    from nova_core.ccboard import inventory
    from nova_core.ccboard.blame import BlameView, vote_pages

    if not config.guild(ctx.guild.id).ccboard.enabled:
        await ctx.respond('ccboard vote records are unavailable here', ephemeral=True)
        return
    await ctx.defer(ephemeral=True)
    try:
        target = await inventory.resolve_target(ctx.author, message_link)
        pages = vote_pages(target, ctx.author)
    except inventory.UntrackedError:
        await ctx.respond("ccboard isn't tracking that message", ephemeral=True)
        return
    except inventory.SourceError as exc:
        logger.info(f'stars: blame stopped at {exc.reason}')
        await ctx.respond(exc.feedback, ephemeral=True)
        return
    except Exception:
        logger.exception(f'stars: could not read tracked votes for guild {ctx.guild.id}')
        await ctx.respond("I couldn't read the tracked votes", ephemeral=True)
        return
    view = BlameView(target) if len(pages) > 1 else None
    message = await _publish_result(ctx, pages[0], view)
    if view:
        view.message = message


async def _leaderboard_embed(ctx: ApplicationContext, rows: list[dict], value_key: str, value_label: str, title: str, *, display_names: dict[str, str] | None = None) -> None:
    """build and send a numbered leaderboard embed."""
    from nova_core.ccboard.builder import format_board_user

    if not rows:
        await ctx.respond(f'no data yet for {title.lower()} {ui_emoji("rockball_player")}', ephemeral=True)
        return

    lines = []
    for i, row in enumerate(rows[:_PAGE_SIZE], start=1):
        user_id = row['_id']
        value = row[value_key]
        lines.append(f'**{i}.** {format_board_user(user_id, display_names)} - **{value}** {value_label}')

    embed = discord.Embed(title=title, description='\n'.join(lines), color=theme_color())
    await ctx.respond(embed=embed)


@leaderboard_group.command(name='most-stars', description='top users by stars received')
async def stars_most_stars(ctx: ApplicationContext):
    guild_id = ctx.guild.id
    try:
        guild_config = config.guild(guild_id)
    except Exception:
        await ctx.respond("I couldn't load this server's config", ephemeral=True)
        return

    if not guild_config.ccboard.enabled:
        await ctx.respond('ccboard is disabled here', ephemeral=True)
        return
    try:
        entry_repo = _get_entry_repo()
    except RuntimeError:
        await ctx.respond("the ccboard isn't ready yet", ephemeral=True)
        return
    rows = await entry_repo.leaderboard_most_stars(guild_id, limit=_PAGE_SIZE, cfg=guild_config.ccboard)
    await _leaderboard_embed(ctx, rows, 'total_stars', f'{guild_config.ccboard.points_label} received', 'Most Points Received', display_names=guild_config.ccboard.display_names)


@leaderboard_group.command(name='most-starred', description='top users by messages on the starboard')
async def stars_most_starred(ctx: ApplicationContext):
    guild_id = ctx.guild.id
    try:
        guild_config = config.guild(guild_id)
    except Exception:
        await ctx.respond("I couldn't load this server's config", ephemeral=True)
        return

    if not guild_config.ccboard.enabled:
        await ctx.respond('ccboard is disabled here', ephemeral=True)
        return
    try:
        entry_repo = _get_entry_repo()
    except RuntimeError:
        await ctx.respond("the ccboard isn't ready yet", ephemeral=True)
        return
    rows = await entry_repo.leaderboard_most_starred(guild_id, limit=_PAGE_SIZE, cfg=guild_config.ccboard)
    await _leaderboard_embed(ctx, rows, 'starred_messages', 'messages starred', 'Most Messages Starred', display_names=guild_config.ccboard.display_names)


@leaderboard_group.command(name='most-given', description='top users by stars given')
async def stars_most_given(ctx: ApplicationContext):
    guild_id = ctx.guild.id
    try:
        guild_config = config.guild(guild_id)
    except Exception:
        await ctx.respond("I couldn't load this server's config", ephemeral=True)
        return

    if not guild_config.ccboard.enabled:
        await ctx.respond('ccboard is disabled here', ephemeral=True)
        return
    try:
        reaction_repo = _get_cc_reaction_repo()
    except RuntimeError:
        await ctx.respond("the ccboard isn't ready yet", ephemeral=True)
        return
    rows = await reaction_repo.leaderboard_most_given(guild_id, limit=_PAGE_SIZE, cfg=guild_config.ccboard)
    await _leaderboard_embed(ctx, rows, 'total_given', 'stars given', 'Most Stars Given', display_names=guild_config.ccboard.display_names)


async def _cc_top_messages_embed(ctx: ApplicationContext, entries: list, guild_id: int, title: str, *, points_label: str = 'stars') -> None:
    """build and send a numbered top-messages embed from BoardEntryDocument list."""
    if not entries:
        await ctx.respond(f'no data yet for {title.lower()} {ui_emoji("rockball_player")}', ephemeral=True)
        return

    lines = []
    for i, entry in enumerate(entries[:_PAGE_SIZE], start=1):
        jump_url = format_message_link(guild_id, entry.channel_id, entry.message_id)
        lines.append(f'**{i}.** {jump_url} - **{entry.net_points}** {points_label}')

    embed = discord.Embed(title=title, description='\n'.join(lines), color=theme_color())
    await ctx.respond(embed=embed)


@leaderboard_group.command(name='top-messages', description='show the top 10 messages by net points')
async def stars_top_messages(ctx: ApplicationContext):
    guild_id = ctx.guild.id
    try:
        guild_config = config.guild(guild_id)
    except Exception:
        await ctx.respond("I couldn't load this server's config", ephemeral=True)
        return

    if not guild_config.ccboard.enabled:
        await ctx.respond('ccboard is disabled on this server', ephemeral=True)
        return

    try:
        entry_repo = _get_entry_repo()
    except RuntimeError:
        await ctx.respond("the ccboard isn't ready yet", ephemeral=True)
        return

    entries = await entry_repo.leaderboard_top_messages(guild_id, limit=_PAGE_SIZE)
    entries = [entry for entry in entries if intake.allows_id(guild_id, entry.channel_id)]
    await _cc_top_messages_embed(ctx, entries, guild_id, 'Top Messages', points_label=guild_config.ccboard.points_label)


# --- extension def ---


def setup(bot: Bot):
    logger.info(f'registered: {__name__}')

    bot.add_application_command(cast('ApplicationCommand', stars_group))
