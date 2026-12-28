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


def _get_sb_repo():
    from nova_core.starboard.handlers import _get_repo

    return _get_repo()


def _get_msg_repo():
    from nova_core.client.messages import _get_repo

    return _get_repo()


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
    try:
        interaction = ctx.interaction
        if interaction is None:
            raise RuntimeError('missing interaction')
        response_msg = await interaction.original_response()
        await entry_repo.append_display_message_id(entry.message_id, response_msg.id, channel_id=response_msg.channel.id)
    except Exception as err:
        logger.warning(f'ccboard: could not store /stars display_message_id: {err}')


async def _show_random_message(ctx: ApplicationContext, *, lost: bool = False) -> None:
    """select by board link for CCBoard or reaction count for legacy Starboard."""
    guild_id = ctx.guild.id

    try:
        guild_config = config.guild(guild_id)
    except Exception:
        await ctx.respond("I couldn't load this server's config", ephemeral=True)
        return

    if guild_config.ccboard.enabled:
        await _show_ccboard_random(ctx, guild_id, guild_config, lost=lost)
        return

    # legacy path
    try:
        sb_repo = _get_sb_repo()
    except RuntimeError:
        await ctx.respond("the starboard isn't ready yet", ephemeral=True)
        return

    doc = await sb_repo.get_random(guild_id, min_total=1 if lost else 2, max_total=1 if lost else None)

    if doc is None:
        label = 'exactly 1 star' if lost else '2+ stars'
        await ctx.respond(f'no messages found with {label} {ui_emoji("rockball_player")}', ephemeral=True)
        return

    from nova_core.starboard.handlers import build_content, build_embeds, dominant_color

    msg_repo = _get_msg_repo()
    msg_doc = await msg_repo.get(doc.message_id)

    if msg_doc is None or not intake.allows_snapshot(guild_id, msg_doc):
        await ctx.respond("I don't have a record of that message", ephemeral=True)
        return

    sb = guild_config.starboard
    jump_url = f'https://discord.com/channels/{guild_id}/{msg_doc.channel_id}/{msg_doc.message_id}'
    content = build_content(doc.reactions, jump_url, sb.emojis) if doc.reactions else f'⭐ **{doc.total_reactions}** | {jump_url}'
    color = dominant_color(doc.reactions, sb.emojis) if doc.reactions else theme_color()
    embeds = await build_embeds(msg_doc, guild_id, color)

    await ctx.respond(content=content, embeds=embeds)
    try:
        from nova_core.client.messages import build_message_doc

        interaction = ctx.interaction
        if interaction is None:
            raise RuntimeError('missing interaction for random starboard response')
        response_msg = await interaction.original_response()
        if not intake.allows_message(guild_id, response_msg):
            return
        response_doc = await build_message_doc(response_msg)
        response_doc.refs.starboard_post = doc.message_id
        await msg_repo.upsert(response_doc)
    except Exception as err:
        logger.warning(f'starboard: could not store random response message - {err}')


@stars_group.command(name='random', description='show a random message posted to the board')
async def stars_random(ctx: ApplicationContext):
    await _show_random_message(ctx)


@stars_group.command(name='lost', description='show a random tracked message without a board post')
async def stars_lost(ctx: ApplicationContext):
    await _show_random_message(ctx, lost=True)


async def _load_original(guild_id: int, channel_id: int, message_id: int) -> discord.Message | None:
    from nova_core.client.core import bot
    from nova_core.client.messages import build_message_doc

    channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
    if not intake.allows_channel(guild_id, channel):
        return None
    message = await channel.fetch_message(message_id)
    if not intake.allows_message(guild_id, message):
        return None
    doc = await build_message_doc(message)
    if not intake.allows_message(guild_id, message):
        return None
    await _get_msg_repo().upsert(doc)
    return message


async def _resolve_recheck_target(
    ctx: ApplicationContext,
    guild_config,
    channel_id: int,
    message_id: int,
    discord_msg: discord.Message,
) -> 'tuple[int, int, discord.Message, bool] | None':
    """resolve the real target of a /stars find command.

    if the message is a bot post in the starboard channel, redirects to the original.
    returns (channel_id, message_id, discord_msg, force) or None if an error was already sent to ctx.
    """
    sb = guild_config.starboard
    if not (sb.channel_id and channel_id == sb.channel_id):
        return (channel_id, message_id, discord_msg, False)

    if discord_msg.author.bot:
        # this is a starboard post; redirect recheck to the original message
        sb_doc = await _get_sb_repo().get_by_starboard_message(message_id)
        if sb_doc is None:
            await ctx.respond("that's a starboard post, but I can't find the message it came from", ephemeral=True)
            return None
        original_id = message_id
        channel_id = sb_doc.channel_id
        message_id = sb_doc.message_id
        logger.info(f'recheck: bot message in starboard channel; redirecting to original {message_id} (was {original_id})')
        try:
            original = await _load_original(ctx.guild.id, channel_id, message_id)
        except Exception:
            logger.exception(f'stars: could not fetch original message {message_id}')
            await ctx.respond("I couldn't get at the original message", ephemeral=True)
            return None
        if original is None:
            await ctx.respond('that message is unavailable', ephemeral=True)
            return None
        return (channel_id, message_id, original, False)

    # non-bot message in the starboard channel; force-bypass the channel guard
    logger.info(f'recheck: non-bot message in starboard channel; force backfilling {message_id}')
    return (channel_id, message_id, discord_msg, True)


def _build_recheck_response(doc_before, doc_after, sb, guild_id: int, message_id: int) -> str:
    """build the response string for a /stars find command.

    determines status, formats emoji breakdown, and returns the full response string.
    """
    if doc_after is None or (not doc_after.reactions and not doc_after.super_reactions):
        logger.info(f'recheck: complete for {message_id} - status=no stars counted weighted_total=0')
        return 'recheck complete; no stars counted'

    if (doc_before is None and doc_after.starboard_message_id is not None) or (doc_before is not None and doc_before.starboard_message_id is None and doc_after.starboard_message_id is not None):
        status = 'post created'
    elif doc_before is None or doc_before.total_reactions != doc_after.total_reactions:
        status = 'updated'
    else:
        status = 'no change'

    logger.info(f'recheck: complete for {message_id} - status={status} weighted_total={doc_after.weighted_total}')

    emoji_parts = []
    all_emojis = set(doc_after.reactions) | set(doc_after.super_reactions)
    for emoji in sorted(all_emojis, key=lambda e: -(len(doc_after.reactions.get(e, [])) + len(doc_after.super_reactions.get(e, [])))):
        normal = len(doc_after.reactions.get(emoji, []))
        super_ = len(doc_after.super_reactions.get(emoji, []))
        if normal + super_ == 0:
            continue
        if super_:
            emoji_parts.append(f'{emoji} {normal + super_} ({super_} super)')
        else:
            emoji_parts.append(f'{emoji} {normal}')
    count_str = ' | '.join(emoji_parts) if emoji_parts else 'no stars counted'

    if doc_after.starboard_message_id and sb.channel_id:
        sb_link = f'https://discord.com/channels/{guild_id}/{sb.channel_id}/{doc_after.starboard_message_id}'
        return f'<{sb_link}>\nrecheck complete - {status} - {count_str}'
    if doc_after.weighted_total < 2:
        return f'recheck complete - {status} - {count_str} (below threshold, no post)'
    return f'recheck complete - {status} - {count_str}'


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


async def _publish_find(ctx: ApplicationContext, content: str) -> None:
    # finish the private defer before sending a separate public followup
    await ctx.interaction.edit_original_response(content=content, allowed_mentions=discord.AllowedMentions.none())
    await ctx.respond(content, ephemeral=False, allowed_mentions=discord.AllowedMentions.none())
    with suppress(discord.NotFound):
        await ctx.interaction.delete_original_response()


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
    private = bool(result.user_error or result.details.get('partial') or not intake.public_source(ctx.guild.id, channel_id))
    content = _find_response(result.details, result.user_error)
    if private:
        await ctx.interaction.edit_original_response(content=content, allowed_mentions=discord.AllowedMentions.none())
        return
    await _publish_find(ctx, content)


@stars_group.command(name='find', description='find the board post, reconcile votes and queue a refresh (admin only)')
@discord.commands.option(name='message_link', required=True, description='paste the full discord link to the original, board post or stars display')
async def stars_find(ctx: ApplicationContext, message_link: str):
    from nova_core.starboard.handlers import parse_jump_url

    parsed = parse_jump_url(message_link.strip())
    if parsed is None:
        await ctx.respond('that does not look like a discord message link', ephemeral=True)
        return

    _link_guild_id, channel_id, message_id = parsed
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

    if guild_config.ccboard.enabled:
        await _find_ccboard(ctx, message_link)
        return

    await _legacy_find(ctx, guild_config, channel_id, message_id)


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
    view = BlameView(target, ctx.interaction) if len(pages) > 1 else None
    await ctx.interaction.edit_original_response(content=pages[0], view=view, allowed_mentions=discord.AllowedMentions.none())


async def _legacy_find(ctx: ApplicationContext, guild_config, channel_id: int, message_id: int) -> None:
    from nova_core.starboard.handlers import backfill_message_reactions

    if not guild_config.starboard.enabled:
        await ctx.respond('starboard rechecks are paused', ephemeral=True)
        return

    try:
        _get_sb_repo()
    except RuntimeError:
        await ctx.respond("the starboard isn't ready yet", ephemeral=True)
        return

    await ctx.defer(ephemeral=True)

    from nova_core.client.core import bot as _bot
    from nova_core.client.messages import build_message_doc

    logger.debug(f'recheck: message {message_id} in channel {channel_id}')

    try:
        channel = _bot.get_channel(channel_id) or await _bot.fetch_channel(channel_id)
        discord_msg = await channel.fetch_message(message_id)
    except Exception:
        logger.exception(f'stars: could not fetch message {message_id} in channel {channel_id}')
        await ctx.respond("I couldn't get at that message", ephemeral=True)
        return

    if not intake.allows_message(ctx.guild.id, discord_msg):
        await ctx.respond('that message is unavailable', ephemeral=True)
        return

    # ensure the message is stored so build_embeds etc. can find it
    try:
        msg_doc = await build_message_doc(discord_msg)
        await _get_msg_repo().upsert(msg_doc)
    except Exception as err:
        logger.warning(f'recheck: failed to store message {message_id}: {err}', exc_info=True)

    resolved = await _resolve_recheck_target(ctx, guild_config, channel_id, message_id, discord_msg)
    if resolved is None:
        return
    channel_id, message_id, discord_msg, force = resolved

    doc_before = await _get_sb_repo().get(message_id)
    await backfill_message_reactions(discord_msg, ctx.guild.id, force=force)
    doc_after = await _get_sb_repo().get(message_id)

    await _publish_find(ctx, _build_recheck_response(doc_before, doc_after, guild_config.starboard, ctx.guild.id, message_id))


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

    if guild_config.ccboard.enabled:
        try:
            entry_repo = _get_entry_repo()
        except RuntimeError:
            await ctx.respond("the ccboard isn't ready yet", ephemeral=True)
            return
        rows = await entry_repo.leaderboard_most_stars(guild_id, limit=_PAGE_SIZE, cfg=guild_config.ccboard)
        await _leaderboard_embed(ctx, rows, 'total_stars', f'{guild_config.ccboard.points_label} received', 'Most Points Received', display_names=guild_config.ccboard.display_names)
        return

    try:
        sb_repo = _get_sb_repo()
    except RuntimeError:
        await ctx.respond("the starboard isn't ready yet", ephemeral=True)
        return
    rows = await sb_repo.leaderboard_most_stars(guild_id, limit=_PAGE_SIZE)
    await _leaderboard_embed(ctx, rows, 'total_stars', 'stars received', 'Most Stars Received')


@leaderboard_group.command(name='most-starred', description='top users by messages on the starboard')
async def stars_most_starred(ctx: ApplicationContext):
    guild_id = ctx.guild.id
    try:
        guild_config = config.guild(guild_id)
    except Exception:
        await ctx.respond("I couldn't load this server's config", ephemeral=True)
        return

    if guild_config.ccboard.enabled:
        try:
            entry_repo = _get_entry_repo()
        except RuntimeError:
            await ctx.respond("the ccboard isn't ready yet", ephemeral=True)
            return
        rows = await entry_repo.leaderboard_most_starred(guild_id, limit=_PAGE_SIZE, cfg=guild_config.ccboard)
        await _leaderboard_embed(ctx, rows, 'starred_messages', 'messages starred', 'Most Messages Starred', display_names=guild_config.ccboard.display_names)
        return

    try:
        sb_repo = _get_sb_repo()
    except RuntimeError:
        await ctx.respond("the starboard isn't ready yet", ephemeral=True)
        return
    rows = await sb_repo.leaderboard_most_starred(guild_id, limit=_PAGE_SIZE)
    await _leaderboard_embed(ctx, rows, 'starred_messages', 'messages starred', 'Most Messages Starred')


@leaderboard_group.command(name='most-given', description='top users by stars given')
async def stars_most_given(ctx: ApplicationContext):
    guild_id = ctx.guild.id
    try:
        guild_config = config.guild(guild_id)
    except Exception:
        await ctx.respond("I couldn't load this server's config", ephemeral=True)
        return

    if guild_config.ccboard.enabled:
        try:
            reaction_repo = _get_cc_reaction_repo()
        except RuntimeError:
            await ctx.respond("the ccboard isn't ready yet", ephemeral=True)
            return
        rows = await reaction_repo.leaderboard_most_given(guild_id, limit=_PAGE_SIZE, cfg=guild_config.ccboard)
        await _leaderboard_embed(ctx, rows, 'total_given', 'stars given', 'Most Stars Given', display_names=guild_config.ccboard.display_names)
        return

    try:
        sb_repo = _get_sb_repo()
    except RuntimeError:
        await ctx.respond("the starboard isn't ready yet", ephemeral=True)
        return
    rows = await sb_repo.leaderboard_most_given(guild_id, limit=_PAGE_SIZE)
    await _leaderboard_embed(ctx, rows, 'total_given', 'stars given', 'Most Stars Given')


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
    entries = [entry for entry in entries if intake.public_source(guild_id, entry.channel_id)]
    await _cc_top_messages_embed(ctx, entries, guild_id, 'Top Messages', points_label=guild_config.ccboard.points_label)


# --- extension def ---


def setup(bot: Bot):
    logger.info(f'registered: {__name__}')

    bot.add_application_command(cast('ApplicationCommand', stars_group))
