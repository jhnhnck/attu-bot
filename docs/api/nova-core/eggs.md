# eggs

egg game feature.

## nova_core.eggs.documents

`apps/bot/nova_core/eggs/documents.py`

nova_core.eggs.documents | MongoDB document models for the eggs feature.

### `EggDocument`

MongoDB document for a collected egg.

### `EggUserDocument`

MongoDB document tracking per-user egg state.

## nova_core.eggs.repositories

`apps/bot/nova_core/eggs/repositories.py`

nova_core.eggs.repositories | MongoDB repositories for the eggs feature.

### `EggRepository`

repository for egg collection documents.

#### `EggRepository.get_oldest_ready`

```python
async EggRepository.get_oldest_ready(self, guild_id: int, user_id: int) -> EggDocument | None
```

fetch the oldest unhatched egg that is ready to hatch.

#### `EggRepository.get_next_unhatched`

```python
async EggRepository.get_next_unhatched(self, guild_id: int, user_id: int) -> EggDocument | None
```

fetch the next unhatched egg (soonest hatches_at).

#### `EggRepository.count_hatched`

```python
async EggRepository.count_hatched(self) -> int
```

return total count of hatched eggs across all guilds.

#### `EggRepository.get_user_egg_stats`

```python
async EggRepository.get_user_egg_stats(self, guild_id: int, user_id: int) -> 'tuple[int, int, dict[str, int]]'
```

return (total_collected, total_hatched, unique_results_per_rarity) in one query.

unique_results_per_rarity maps rarity -> count of distinct creature emojis hatched.

#### `EggRepository.leaderboard_most_hatched`

```python
async EggRepository.leaderboard_most_hatched(self, guild_id: int, limit: int=10) -> list[dict]
```

return top users by total hatched egg count for a guild.

#### `EggRepository.leaderboard_most_unique`

```python
async EggRepository.leaderboard_most_unique(self, guild_id: int, limit: int=10) -> list[dict]
```

return top users by count of distinct hatched creature types for a guild.

#### `EggRepository.get_oldest_unhatched_by_rarity`

```python
async EggRepository.get_oldest_unhatched_by_rarity(self, guild_id: int, user_id: int, rarity: str) -> 'EggDocument | None'
```

fetch the oldest unhatched egg of a specific rarity for a user.

#### `EggRepository.get_oldest_hatched_by_result`

```python
async EggRepository.get_oldest_hatched_by_result(self, guild_id: int, user_id: int, result: str) -> 'EggDocument | None'
```

fetch the oldest hatched egg with a specific result emoji for a user.

#### `EggRepository.list_unhatched`

```python
async EggRepository.list_unhatched(self, guild_id: int, user_id: int) -> 'list[EggDocument]'
```

return all unhatched eggs for a user, sorted by hatches_at ascending.

#### `EggRepository.list_hatched`

```python
async EggRepository.list_hatched(self, guild_id: int, user_id: int) -> 'list[EggDocument]'
```

return all hatched eggs for a user, sorted by collected_at ascending.

### `EggUserRepository`

repository for per-user egg state documents.

#### `EggUserRepository.list_all`

```python
async EggUserRepository.list_all(self, guild_id: int) -> list[EggUserDocument]
```

return all egg user documents for a guild.

## nova_core.eggs.data

`apps/bot/nova_core/eggs/data.py`

nova_core.eggs.data | egg game constants: rarities, pools, durations, drop weights.

## nova_core.eggs.emojis

`apps/bot/nova_core/eggs/emojis.py`

nova_core.eggs.emojis | egg emoji rendering and discord upload helpers.

#### `render_egg`

```python
async render_egg(rarity: str) -> bytes
```

render the egg SVG for the given rarity to PNG bytes.

#### `ensure_egg_emojis`

```python
async ensure_egg_emojis(guild: discord.Guild) -> dict[str, discord.Emoji]
```

ensure all five rarity egg emojis exist on guild; create any that are missing.

returns a mapping of rarity -> Emoji.

#### `ensure_progress_emojis`

```python
async ensure_progress_emojis(guild: discord.Guild) -> dict[str, discord.Emoji]
```

ensure all 6 progress bar emojis exist on guild; create any missing.

returns mapping of segment_key -> Emoji.
keys: left_full, left_empty, none_full, none_empty, right_full, right_empty.

#### `render_progress_bar`

```python
render_progress_bar(filled: int, total: int, segments: int=10) -> str
```

render a discord emoji progress bar string.

segments = total bar width (1 left cap + middles + 1 right cap).
falls back to unicode blocks if progress_emojis not configured.

## nova_core.eggs.hatching

`apps/bot/nova_core/eggs/hatching.py`

nova_core.eggs.hatching | egg game core logic.

#### `get_or_create_user_thread`

```python
async get_or_create_user_thread(guild_id: int, user_id: int, username: str, user_doc: EggUserDocument | None=None) -> discord.Thread | None
```

retrieve the egg thread for a user, creating it if it doesn't exist yet.

returns None if the eggs channel is not configured (channels.eggs == 0 or channel not in cache).

#### `collect_egg`

```python
async collect_egg(guild_id: int, user_id: int, username: str) -> tuple[str, float | None]
```

collect an egg for a user.

returns (jump_url, None) on success.
returns ('cooldown', ready_at) when the user is still on cooldown (ready_at is a unix timestamp).
returns ('no_channel', None) when the eggs channel is not configured.

#### `run_hatch_animation`

```python
async run_hatch_animation(message: discord.Message | discord.PartialMessage, result: str, rarity: str) -> None
```

run the three-stage hatch animation on a thread message.

#### `hatch_egg`

```python
async hatch_egg(guild_id: int, user_id: int) -> tuple[str, float | None]
```

hatch the oldest ready egg for a user.

returns (jump_url, None) when a hatch was triggered.
returns ('cooldown', ready_at) when the user is on hatch cooldown.
returns ('', next_hatches_at) when no egg is ready yet.
returns ('no_eggs', None) when the user has no eggs at all.

#### `transfer_egg`

```python
async transfer_egg(guild_id: int, egg_id: str, from_user_id: int, to_user_id: int, to_username: str) -> str
```

transfer an egg from one user to another. returns the jump_url of the new message.

deletes the original thread message and reposts the egg in the recipient's thread.
raises ValueError if the egg is not found or not owned by from_user_id.
