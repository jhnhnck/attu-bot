# trees

family tree feature.

## nova_core.trees.documents

`apps/bot/nova_core/trees/documents.py`

nova_core.trees.documents | FamilyEcho family tree document.

### `FamilyDocument`

MongoDB document for a registered FamilyEcho family tree.

## nova_core.trees.repositories

`apps/bot/nova_core/trees/repositories.py`

nova_core.trees.repositories | FamilyEcho family tree repository.

### `FamilyRepository`

repository for registered FamilyEcho family trees.

#### `FamilyRepository.upsert`

```python
async FamilyRepository.upsert(self, doc: FamilyDocument) -> None
```

save or update a family record keyed by (guild_id, name).

#### `FamilyRepository.get`

```python
async FamilyRepository.get(self, guild_id: int, name: str) -> FamilyDocument | None
```

fetch a family by guild and normalized name.

#### `FamilyRepository.list_all`

```python
async FamilyRepository.list_all(self, guild_id: int) -> list[FamilyDocument]
```

list all registered families for a guild.

## nova_core.trees.families

`apps/bot/nova_core/trees/families.py`

nova_core.trees.families | FamilyEcho family tracking.

#### `is_family_file`

```python
is_family_file(content: str) -> bool
```

return True if content is a FamilyScript or Family Echo GEDCOM file.

#### `get_viewer_url`

```python
async get_viewer_url(file_content: str) -> str
```

POST the FamilyScript content to FamilyEcho and return the temporary viewer URL.

the returned URL is valid for approximately 24 hours.
raises ValueError if the API returns an error response.
raises httpx.HTTPError on network failure.

#### `get_family`

```python
async get_family(guild_id: int, name: str) -> FamilyDocument | None
```

fetch a family by guild and name (case-insensitive).

#### `save_family`

```python
async save_family(doc: FamilyDocument) -> None
```

persist a family record.

#### `list_families`

```python
async list_families(guild_id: int) -> list[FamilyDocument]
```

return all registered families for a guild.
