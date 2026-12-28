# SPDX-License-Identifier: Apache-2.0
"""nova_core.ccboard.blame | public pages of recorded board votes."""

from contextlib import suppress

import discord

from nova_core.ccboard import inventory
from nova_core.ccboard.documents import ReactionDocument
from nova_core.client.util import format_message_link


def vote_line(vote: ReactionDocument, board_id: int | None = None) -> str:
    """format a stored vote with its physical source and observation time."""
    location = 'location unknown'
    if vote.source_channel_id > 0 and vote.source_message_id > 0:
        label = 'original' if vote.source_message_id == vote.message_id else 'board post' if vote.source_message_id == board_id else 'display'
        link = format_message_link(vote.guild_id, vote.source_channel_id, vote.source_message_id)
        location = f'[{label}](<{link}>)'
    timestamp = f'<t:{vote.reacted_at}:f>' if vote.reacted_at > 0 else 'unknown'
    kind = ' super' if vote.is_super else ''
    return f'{vote.emoji_str[:80]}{kind} {vote.point_value:+d} · {location} · <@{vote.user_id}> · tracked at {timestamp}'


def vote_pages(target: inventory.Target, caller: discord.Member) -> list[str]:
    """rank stored votes without fetching or quoting their source messages."""
    entry = target.entry
    if caller.id != target.caller_id or caller.guild.id != entry.guild_id:
        raise inventory.SourceError
    active = [vote for vote in target.votes.values() if not vote.removed]
    if not active:
        if entry.net_points or entry.positive_points:
            return ['the stored score has no active voter records']
        return ['no active votes tracked for that message']

    cfg = target.settings
    weights = {vote.user_id: vote.point_value for vote in active}
    author = entry.effective_author_id or entry.author_id
    winners = set(cfg.winning_accounts(weights, author).values())
    net, positive = cfg.vote_totals(weights, author)
    heading = f'**{net} {"point" if abs(net) == 1 else "points"}** · {len(active)} tracked · {len(winners)} counted'
    if (net, positive) != (entry.net_points, entry.positive_points):
        heading += f'\nstored score {entry.net_points} ({entry.positive_points} positive) differs from tracked votes ({positive} positive)'

    lines = []
    pages = []
    for vote in sorted(active, key=lambda row: (-row.point_value, row.reacted_at, row.user_id)):
        line = vote_line(vote, entry.starboard_message_id)
        if vote.user_id not in winners:
            line += ' · not counted (linked account or self-vote)'
        if lines and len('\n'.join([heading, *lines, line])) > 1950:
            pages.append('\n'.join([heading, *lines]))
            lines = []
        lines.append(line)
    pages.append('\n'.join([heading, *lines]))
    if len(pages) == 1:
        return pages
    return [f'{page}\n-# page {number} of {len(pages)}' for number, page in enumerate(pages, 1)]


class BlameView(discord.ui.View):
    """recheck the invoker and source visibility when navigating a public report."""

    def __init__(self, target: inventory.Target):
        super().__init__(timeout=120)
        self.target = target
        self.message: discord.WebhookMessage | None = None
        self.index = 0

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.guild_id == self.target.entry.guild_id and interaction.user.id == self.target.caller_id:
            return True
        await interaction.response.send_message('only the person who requested these votes can change pages', ephemeral=True)
        return False

    async def move(self, interaction: discord.Interaction, step: int) -> None:
        if not await self.interaction_check(interaction):
            return
        await interaction.response.defer()
        try:
            await inventory.validate_target(self.target, interaction.user)
            pages = vote_pages(self.target, interaction.user)
        except inventory.SourceError:
            self.stop()
            await interaction.edit_original_response(content='the votes or access changed, run /stars blame again', view=None)
            return
        self.index = min(max(0, self.index + step), len(pages) - 1)
        self.previous.disabled = self.index == 0
        self.next_page.disabled = self.index == len(pages) - 1
        await interaction.edit_original_response(content=pages[self.index], view=self, allowed_mentions=discord.AllowedMentions.none())

    @discord.ui.button(label='Previous', style=discord.ButtonStyle.secondary, disabled=True)
    async def previous(self, button: discord.ui.Button, interaction: discord.Interaction):
        await self.move(interaction, -1)

    @discord.ui.button(label='Next', style=discord.ButtonStyle.secondary)
    async def next_page(self, button: discord.ui.Button, interaction: discord.Interaction):
        await self.move(interaction, 1)

    async def on_timeout(self) -> None:
        self.stop()
        with suppress(discord.HTTPException):
            if self.message is not None:
                await self.message.edit(view=None)
