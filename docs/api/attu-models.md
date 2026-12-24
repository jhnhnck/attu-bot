# attu-models

shared mongodb document models and repository base classes.

## attu_models.documents

`packages/shared-models/attu_models/documents.py`

attu_models.documents | pydantic models for MongoDB documents.

### `GuildConfigDocument`

MongoDB document for guild configuration.

### `ThemeDocument`

MongoDB document for theme configuration.

### `SystemConfigDocument`

MongoDB document for system configuration.

### `YearMarkerDocument`

MongoDB document for year markers.

### `YearDocument`

MongoDB document for year records.

### `MessageAuthor`

author info snapshot embedded in a MessageDocument.

### `MessageContent`

message body and media embedded in a MessageDocument.

### `MessageRefs`

cross-references to other messages embedded in a MessageDocument.

### `MessageDocument`

MongoDB document for a stored Discord message.

## attu_models.repositories

`packages/shared-models/attu_models/repositories.py`

attu_models.repositories | MongoDB repository classes.

### `ConfigRepository`

repository for guild and global configuration documents.

#### `ConfigRepository.init_indexes`

```python
async ConfigRepository.init_indexes(self)
```

create required indexes.

#### `ConfigRepository.get_guild`

```python
async ConfigRepository.get_guild(self, guild_id: int) -> GuildConfigDocument | None
```

fetch guild config by ID.

#### `ConfigRepository.save_guild`

```python
async ConfigRepository.save_guild(self, config: 'GuildConfig')
```

save guild config (upsert).

#### `ConfigRepository.update_guild_field`

```python
async ConfigRepository.update_guild_field(self, guild_id: int, field_path: str, value)
```

update a specific nested field using dot notation.

#### `ConfigRepository.save_theme`

```python
async ConfigRepository.save_theme(self, theme: 'BotTheme')
```

save theme.

#### `ConfigRepository.save_system`

```python
async ConfigRepository.save_system(self, system: SystemConfigDocument)
```

save system config.

### `YearMarkerRepository`

repository for year marker documents.

#### `YearMarkerRepository.create`

```python
async YearMarkerRepository.create(self, guild: int, channel: int, message: int, year: int, exact: bool=False, wiki_page: bool=False)
```

create new marker.

#### `YearMarkerRepository.get_any_for_guild_year`

```python
async YearMarkerRepository.get_any_for_guild_year(self, guild: int, year: int) -> YearMarkerDocument | None
```

get any marker for a guild+year (used as the canonical timestamp reference).

#### `YearMarkerRepository.update`

```python
async YearMarkerRepository.update(self, channel: int, year: int, **kwargs)
```

update marker fields.

#### `YearMarkerRepository.upsert`

```python
async YearMarkerRepository.upsert(self, guild: int, channel: int, message: int, year: int, exact: bool=False, wiki_page: bool=False)
```

insert or update marker (upsert).

#### `YearMarkerRepository.get_or_create`

```python
async YearMarkerRepository.get_or_create(self, guild: int, channel: int, year: int, message: int)
```

get existing marker or create new.

#### `YearMarkerRepository.all_for_guild`

```python
async YearMarkerRepository.all_for_guild(self, guild: int) -> list[YearMarkerDocument]
```

get all markers for a guild.

### `YearRepository`

repository for year documents.

#### `YearRepository.create`

```python
async YearRepository.create(self, guild: int, year: int, start_time: int, end_time: int=0, duration: int=0, notes: str='')
```

create new year record.

#### `YearRepository.update`

```python
async YearRepository.update(self, guild: int, year: int, **kwargs)
```

update year fields.

#### `YearRepository.upsert`

```python
async YearRepository.upsert(self, guild: int, year: int, start_time: int, end_time: int=0, duration: int=0, notes: str='')
```

insert or update year record (upsert).

#### `YearRepository.get_or_create`

```python
async YearRepository.get_or_create(self, guild: int, year: int, start_time: int)
```

get existing year or create new.

#### `YearRepository.all_for_guild`

```python
async YearRepository.all_for_guild(self, guild: int) -> list[YearDocument]
```

get all years for a guild, sorted by year ascending.

#### `YearRepository.get_latest`

```python
async YearRepository.get_latest(self, guild: int) -> YearDocument | None
```

get the highest-numbered year for a guild.

### `MessageRepository`

repository for stored Discord messages.

#### `MessageRepository.upsert`

```python
async MessageRepository.upsert(self, doc: MessageDocument)
```

insert or update a message document.

#### `MessageRepository.get`

```python
async MessageRepository.get(self, message_id: int) -> MessageDocument | None
```

fetch a message by its ID.

#### `MessageRepository.mark_edited`

```python
async MessageRepository.mark_edited(self, message_id: int, content: str, edited_at: int)
```

update content and edited timestamp on an existing message.

#### `MessageRepository.mark_deleted`

```python
async MessageRepository.mark_deleted(self, message_id: int, deleted_at: int)
```

soft-delete a single message.

#### `MessageRepository.mark_bulk_deleted`

```python
async MessageRepository.mark_bulk_deleted(self, message_ids: list[int], deleted_at: int)
```

soft-delete multiple messages in one operation.

#### `MessageRepository.get_latest_in_channel`

```python
async MessageRepository.get_latest_in_channel(self, guild_id: int, channel_id: int) -> int | None
```

return the highest message_id stored for a channel (used as backfill cursor).

#### `MessageRepository.get_all_message_ids_in_channel`

```python
async MessageRepository.get_all_message_ids_in_channel(self, guild_id: int, channel_id: int) -> set[int]
```

return a set of all stored message_ids for a channel - used for efficient full-scan backfill.

#### `MessageRepository.distinct_author_ids`

```python
async MessageRepository.distinct_author_ids(self, guild_id: int) -> list[int]
```

return all unique author ids stored for a guild.

#### `MessageRepository.update_author_name`

```python
async MessageRepository.update_author_name(self, author_id: int, author_name: str) -> int
```

set author.name on every message by this author; returns modified count.

#### `MessageRepository.find_bot_header`

```python
async MessageRepository.find_bot_header(self, guild_id: int, channel_id: int, content_prefix: str, after: int, before: int) -> int | None
```

return the message_id of the earliest bot message starting with content_prefix in the time window.

`after` and `before` are inclusive/exclusive unix timestamps respectively.

#### `MessageRepository.find_author_message`

```python
async MessageRepository.find_author_message(self, guild_id: int, channel_id: int, author_ids: list[int], after: int, before: int) -> int | None
```

return the message_id of the earliest message by any of the given author_ids in the time window.

#### `MessageRepository.find_first_message`

```python
async MessageRepository.find_first_message(self, guild_id: int, channel_id: int, after: int, before: int) -> int | None
```

return the message_id of the chronologically first message in the time window.

#### `MessageRepository.get_message_ids_in_window`

```python
async MessageRepository.get_message_ids_in_window(self, guild_id: int, channel_id: int, after: int, before: int) -> list[int]
```

return message ids created within [after, before) that are not already deleted.

#### `MessageRepository.get_in_channels_since`

```python
async MessageRepository.get_in_channels_since(self, guild_id: int, channel_ids: list[int], since_timestamp: int) -> list[MessageDocument]
```

fetch all non-deleted messages from the given channels since since_timestamp, sorted by created_at asc.

## attu_models.connection

`packages/shared-models/attu_models/connection.py`

attu_models.connection | MongoDB connection manager with retry.

### `MongoStorage`

MongoDB connection manager using pymongo async API.

#### `MongoStorage.connect`

```python
async MongoStorage.connect(self, url: str, name: str, timeout: int=30000, socket_timeout: int | None=30000) -> AsyncDatabase
```

initialize MongoDB connection with retry on transient failures.

args:
    url: MongoDB connection URL (e.g. 'mongodb://localhost:27017')
    name: database name
    timeout: connection/server-selection timeout in milliseconds (default: 30000ms = 30s)
    socket_timeout: per-operation socket timeout in ms; None disables it (default: 30000ms = 30s)

returns:
    AsyncDatabase: the connected database instance

raises:
    RuntimeError: if all connection attempts fail

#### `MongoStorage.get_db`

```python
MongoStorage.get_db(self) -> AsyncDatabase
```

get the database instance.

#### `MongoStorage.close`

```python
async MongoStorage.close(self)
```

close the MongoDB connection.
