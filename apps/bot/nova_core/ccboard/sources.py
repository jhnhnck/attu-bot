# SPDX-License-Identifier: Apache-2.0
"""nova_core.ccboard.sources | candidate channels for tracked reaction sources."""

from collections.abc import Iterable

from nova_core.ccboard.documents import BoardEntryDocument, ReactionDocument


def source_channels(entry: BoardEntryDocument, board_channel_id: int, votes: Iterable[ReactionDocument]) -> dict[int, int | None]:
    """map physical message ids to candidate channels, leaving gaps and conflicts unresolved."""
    candidates: dict[int, set[int]] = {entry.message_id: {entry.channel_id}}
    if entry.starboard_message_id:
        candidates.setdefault(entry.starboard_message_id, set()).add(board_channel_id)
    for display_id in entry.display_message_ids:
        candidates.setdefault(display_id, set())
    for location in entry.display_locations:
        if location.message_id in entry.display_message_ids:
            candidates[location.message_id].add(location.channel_id)

    # removed votes can locate known displays but cannot revive an expired source
    relevant = [vote for vote in votes if vote.guild_id == entry.guild_id and vote.message_id == entry.message_id]
    for vote in relevant:
        if not vote.removed:
            candidates.setdefault(vote.source_message_id, set())
    for vote in relevant:
        if vote.source_message_id in candidates and vote.source_channel_id > 0:
            candidates[vote.source_message_id].add(vote.source_channel_id)

    result: dict[int, int | None] = {}
    for message_id, channels in candidates.items():
        valid = {channel for channel in channels if channel > 0}
        result[message_id] = valid.pop() if len(valid) == 1 else None
    return result
