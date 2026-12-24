# bridge

http bridge between the discord bot and the fastapi server.

## nova_core.bridge.router

`apps/bot/nova_core/bridge/router.py`

nova_core.bridge.router | bridge endpoints + uvicorn task launcher.

#### `health`

```python
async health() -> dict[str, Any]
```

liveness probe; reports schema versions for compose's healthcheck-gated server boot.

#### `reload_config`

```python
async reload_config(req: ReloadRequest) -> dict[str, Any]
```

handle config reloads synchronously from the bridge server.

#### `build_app`

```python
build_app() -> FastAPI
```

assemble the fastapi app; exposed for tests + e2e signed-curl scripts.

#### `start_bridge_task`

```python
start_bridge_task() -> None
```

schedule the bridge uvicorn server on the bot's event loop after on_ready.

using bot.loop avoids a second event loop and lets bridge handlers await
pycord coroutines (fetch_guild, fetch_user) directly.

## nova_core.bridge.hmac

`apps/bot/nova_core/bridge/hmac.py`

nova_core.bridge.hmac | request signing + verification for the bridge.

#### `sign`

```python
sign(secret: str, method: str, path: str, body: bytes, timestamp: int | None=None) -> str
```

produce an x-bridge-signature header value for a request.

callers (the server's bridge_client, e2e tests) build the same payload from the
outbound request and attach the result as the signature header.

#### `verify`

```python
async verify(request: Request) -> None
```

fastapi dependency; rejects requests with missing, stale, or invalid signatures.

## nova_core.bridge.discord_integration

`apps/bot/nova_core/bridge/discord_integration.py`

nova_core.bridge.discord_integration | discord API integration using pycord.

### `DiscordCache`

simple in-memory cache for Discord API results.

#### `get_guild_channels`

```python
async get_guild_channels(guild_id: int) -> list[dict[str, Any]] | None
```

fetch all channels for a guild using Pycord, including threads.

#### `get_guild_roles`

```python
async get_guild_roles(guild_id: int) -> list[dict[str, Any]] | None
```

fetch all roles for a guild using Pycord.

#### `get_user_info`

```python
async get_user_info(user_id: int) -> dict[str, Any] | None
```

fetch user information using Pycord.

#### `get_guild_info`

```python
async get_guild_info(guild_id: int) -> dict[str, Any] | None
```

fetch guild information using Pycord.

#### `get_users_info`

```python
async get_users_info(user_ids: list[int]) -> list[dict[str, Any]]
```

fetch user information for multiple user IDs.

#### `invalidate_guild_cache`

```python
invalidate_guild_cache(guild_id: int)
```

invalidate cache for a specific guild.
