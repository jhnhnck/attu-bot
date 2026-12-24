# starboard

legacy reaction board (being superseded by ccboard).

## nova_core.starboard.documents

`apps/bot/nova_core/starboard/documents.py`

nova_core.starboard.documents | starboard document models.

### `StarredMessageDocument`

MongoDB document tracking stars earned by a message.

## nova_core.starboard.repositories

`apps/bot/nova_core/starboard/repositories.py`

nova_core.starboard.repositories | starboard repository.

### `StarboardRepository`

repository for starred message documents.

#### `StarboardRepository.add_reaction`

```python
async StarboardRepository.add_reaction(self, message_id: int, emoji: str, user_id: int) -> StarredMessageDocument | None
```

add a user to the normal reaction list; skips if they already super-reacted for this emoji.

returns the updated doc or None if the document was not found.

#### `StarboardRepository.add_super_reaction`

```python
async StarboardRepository.add_super_reaction(self, message_id: int, emoji: str, user_id: int) -> StarredMessageDocument | None
```

add a user to the super reaction list; removes them from normal reactions if present.

returns the updated doc or None if the document was not found.

#### `StarboardRepository.remove_reaction`

```python
async StarboardRepository.remove_reaction(self, message_id: int, emoji: str, user_id: int) -> StarredMessageDocument | None
```

remove a user from the normal reaction list; returns the updated doc or None if not found.

#### `StarboardRepository.remove_super_reaction`

```python
async StarboardRepository.remove_super_reaction(self, message_id: int, emoji: str, user_id: int) -> StarredMessageDocument | None
```

remove a user from the super reaction list; returns the updated doc or None if not found.

#### `StarboardRepository.clear_emoji_reactions`

```python
async StarboardRepository.clear_emoji_reactions(self, message_id: int, emoji: str) -> StarredMessageDocument | None
```

clear all normal and super reactions for a specific emoji; returns updated doc or None if not found.

#### `StarboardRepository.clear_all_reactions`

```python
async StarboardRepository.clear_all_reactions(self, message_id: int) -> StarredMessageDocument | None
```

clear all reactions (all emojis, normal and super) from a message; returns updated doc or None if not found.

#### `StarboardRepository.set_starboard_message`

```python
async StarboardRepository.set_starboard_message(self, message_id: int, starboard_message_id: int | None)
```

link or unlink a starboard channel post to this document.

#### `StarboardRepository.set_reply_created`

```python
async StarboardRepository.set_reply_created(self, message_id: int)
```

mark that a reply post has been sent for an uneditable predecessor post.

#### `StarboardRepository.delete`

```python
async StarboardRepository.delete(self, message_id: int) -> bool
```

delete a starred message document by message_id; returns True if a document was deleted.

#### `StarboardRepository.get_random`

```python
async StarboardRepository.get_random(self, guild_id: int, min_total: int, max_total: int | None=None) -> StarredMessageDocument | None
```

return a random document matching the total_reactions range using $sample.

#### `StarboardRepository.leaderboard_most_stars`

```python
async StarboardRepository.leaderboard_most_stars(self, guild_id: int, limit: int=10) -> list[dict]
```

top users by total stars received (sum of all reaction list lengths on their messages).

#### `StarboardRepository.leaderboard_most_starred`

```python
async StarboardRepository.leaderboard_most_starred(self, guild_id: int, limit: int=10) -> list[dict]
```

top users by number of messages that reached the starboard.

#### `StarboardRepository.leaderboard_most_given`

```python
async StarboardRepository.leaderboard_most_given(self, guild_id: int, limit: int=10) -> list[dict]
```

top users by total stars given across all emojis.

#### `StarboardRepository.total_for_guild`

```python
async StarboardRepository.total_for_guild(self, guild_id: int) -> int
```

count of all starred message documents for a guild.

#### `StarboardRepository.sum_reactions_for_guild`

```python
async StarboardRepository.sum_reactions_for_guild(self, guild_id: int) -> int
```

sum of total_reactions across all documents for a guild.

#### `StarboardRepository.mark_source_deleted`

```python
async StarboardRepository.mark_source_deleted(self, message_id: int) -> None
```

mark a starred doc's source message as deleted so backfill skips it.

#### `StarboardRepository.get_all_pending`

```python
async StarboardRepository.get_all_pending(self, guild_id: int) -> list[StarredMessageDocument]
```

return starred docs that have not yet been posted to the starboard channel.

## nova_core.starboard.handlers

`apps/bot/nova_core/starboard/handlers.py`

nova_core.starboard.handlers | starboard logic.

#### `dominant_color`

```python
dominant_color(reactions: dict[str, list[int]], emoji_colors: dict[str, str], fallback: int | None=None, super_reactions: dict[str, list[int]] | None=None) -> int
```

return the color for the emoji with the highest weighted reaction count.

#### `build_content`

```python
build_content(reactions: dict[str, list[int]], jump_url: str, emoji_colors: dict[str, str], super_reactions: dict[str, list[int]] | None=None) -> str
```

build the starboard message content string - e.g. '⭐ **4** | 🌟 **1.5** | https://...'.

#### `parse_starboard_content`

```python
parse_starboard_content(content: str) -> tuple[dict[str, int], str | None]
```

parse a legacy starboard content string into (emoji_counts, jump_url).

returns ({emoji: count}, jump_url) where jump_url may be None if not found.
splits on ' | ' first so emoji names are never contaminated by the separator.

#### `parse_jump_url`

```python
parse_jump_url(url: str) -> tuple[int, int, int] | None
```

extract (guild_id, channel_id, message_id) from a discord jump url, or None.

#### `build_embeds`

```python
async build_embeds(message_doc: 'MessageDocument', guild_id: int, color: int) -> list[discord.Embed]
```

build the list of Discord embeds that reproduce the original message in the starboard.

handles: standard text, images (single and multiple), replies, and stored link preview embeds.

#### `backfill_message_reactions`

```python
async backfill_message_reactions(message: discord.Message, guild_id: int, *, force: bool=False) -> None
```

process all existing reactions on a discord message for starboard backfill.

intended to be called during channel backfill for messages we hadn't seen before.
no-ops on the starboard channel itself (unless force=True) or unconfigured emojis.
force=True bypasses the starboard channel guard so /stars recheck can process
non-bot messages posted directly in the starboard channel.
always merges into existing data - never removes stars not found in discord.

#### `handle_star_add`

```python
async handle_star_add(guild_id: int, channel_id: int, message_id: int, user_id: int, emoji_str: str, is_burst: bool=False) -> None
```

process a new star reaction on either an original message or a starboard message.

creates the starboard document if needed, then posts or updates the starboard entry.
super reactions (is_burst=True) count as 1.5 stars; a user can only have one type per emoji.

#### `handle_star_remove`

```python
async handle_star_remove(guild_id: int, channel_id: int, message_id: int, user_id: int, emoji_str: str, is_burst: bool=False) -> None
```

process a star removal; updates the starboard post if it exists.

#### `handle_star_clear`

```python
async handle_star_clear(guild_id: int, channel_id: int, message_id: int) -> None
```

process an all-reactions-cleared event; wipes the doc's reaction state and syncs the post.

#### `handle_star_clear_emoji`

```python
async handle_star_clear_emoji(guild_id: int, channel_id: int, message_id: int, emoji_str: str) -> None
```

process a single-emoji-cleared event; removes that emoji from the doc and syncs the post.
