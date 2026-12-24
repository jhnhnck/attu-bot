# attu-server

fastapi web server for guild config management.

## attu_server.main

`apps/server/attu_server/main.py`

attu_server.main | fastapi app factory + lifespan + middleware.

## attu_server.config

`apps/server/attu_server/config.py`

attu_server.config | server-side TOML loader; reuses attu-bot.toml.

### `AuthConfig`

attu-server auth material; reads [auth.server] in the shared toml.

#### `load_config`

```python
load_config(path: Path | None=None) -> ServerConfig
```

load + validate the shared attu-bot.toml from disk.

## attu_server.deps

`apps/server/attu_server/deps.py`

attu_server.deps | fastapi dependencies (config, storage, bridge client).

## attu_server.preflight

`apps/server/attu_server/preflight.py`

attu_server.preflight | refuse to start when mongo schema is incompatible.

#### `check_schema`

```python
async check_schema(storage: MongoStorage) -> None
```

fail closed if the bot has not yet migrated the db to a compatible schema.

the bot owns migrations; the server only reads. compose's depends_on holds the
server back until the bot reports healthy, but this is the belt-and-braces check
in case compose ordering is bypassed (local dev, kube, etc.).

## attu_server.bridge_client

`apps/server/attu_server/bridge_client.py`

attu_server.bridge_client | signed httpx client for the bot bridge.

### `BridgeError`

raised when the bot bridge is unreachable or returns a non-success status.

### `BridgeClient`

thin signed-httpx wrapper over the bot's localhost bridge.

ttl-cached for read-only discord lookups (channels, roles, guild info, users).
callers are responsible for invalidating when config changes.

#### `BridgeClient.post_op`

```python
async BridgeClient.post_op(self, path: str, json: Any=None, *, timeout: float | None=None) -> Any
```

call a bridge ops POST endpoint; raises on non-2xx, returns parsed json.

#### `BridgeClient.get_op`

```python
async BridgeClient.get_op(self, path: str, params: dict | None=None, *, timeout: float | None=None) -> Any
```

call a bridge ops GET endpoint; raises on non-2xx, returns parsed json.

## attu_server.api.me

Retired with the web interface.

## attu_server.api.admin.ping

`apps/server/attu_server/api/admin/ping.py`

attu_server.api.admin.ping | GET /api/admin/ping - liveness probe for auth'd callers.

## attu_server.api.admin.reload

`apps/server/attu_server/api/admin/reload.py`

attu_server.api.admin.reload | config reload trigger endpoints.

## attu_server.api.admin.guilds

`apps/server/attu_server/api/admin/guilds.py`

attu_server.api.admin.guilds | guild listing endpoints.

## attu_server.api.admin.slugs

`apps/server/attu_server/api/admin/slugs.py`

attu_server.api.admin.slugs | slug generation helpers for admin routes.

#### `slugify`

```python
slugify(name: str) -> str
```

strip non-alphanumeric/space/dash chars, lowercase, spaces to dashes, collapse dashes.

#### `make_slug_map`

```python
make_slug_map(items: list[dict]) -> dict[str, dict]
```

build {slug: item} map; collision resolution: base, -2, -3, ...

#### `resolve_guild_id`

```python
resolve_guild_id(slug: str, guild_slug_map: dict[str, dict]) -> int | None
```

return the integer guild id for a slug, or None if not found.

guild_slug_map is the output of _build_guild_slug_map (slug -> {id, name, role}).
id values from the bridge are strings; this helper centralizes the int cast.

## attu_server.api.admin.config_routes

`apps/server/attu_server/api/admin/config_routes.py`

attu_server.api.admin.config_routes | guild config get/set via dot-path key.

## attu_server.api.admin.features

`apps/server/attu_server/api/admin/features.py`

attu_server.api.admin.features | per-guild feature enable/disable endpoints.

## attu_server.api.admin.fix

`apps/server/attu_server/api/admin/fix.py`

attu_server.api.admin.fix | (empty; legacy recalculate-starboard endpoint removed).
