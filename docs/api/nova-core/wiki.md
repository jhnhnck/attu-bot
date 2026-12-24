# wiki

mediawiki integration feature.

## nova_core.wiki.documents

`apps/bot/nova_core/wiki/documents.py`

nova_core.wiki.documents | wiki document models.

### `WikiViewDocument`

persistent state for a WikiLookupView instance.

## nova_core.wiki.repositories

`apps/bot/nova_core/wiki/repositories.py`

nova_core.wiki.repositories | wiki repository classes.

### `WikiViewRepository`

repository for persistent wiki lookup view state.

#### `WikiViewRepository.upsert`

```python
async WikiViewRepository.upsert(self, doc: WikiViewDocument) -> None
```

insert or update view state.

#### `WikiViewRepository.get`

```python
async WikiViewRepository.get(self, message_id: int) -> WikiViewDocument | None
```

fetch view state by message id.

#### `WikiViewRepository.delete`

```python
async WikiViewRepository.delete(self, message_id: int) -> None
```

delete view state by message id.

#### `WikiViewRepository.delete_expired`

```python
async WikiViewRepository.delete_expired(self) -> int
```

delete all expired view documents; returns count deleted.

#### `WikiViewRepository.all_active`

```python
async WikiViewRepository.all_active(self) -> list[WikiViewDocument]
```

return all non-expired view documents.

#### `wire_wiki_command_repo`

```python
wire_wiki_command_repo(database: AsyncDatabase) -> WikiViewRepository
```

create WikiViewRepository, wire it into commands.wiki, and schedule index init.
