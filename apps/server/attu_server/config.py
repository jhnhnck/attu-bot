# SPDX-License-Identifier: Apache-2.0
"""attu_server.config | server-side TOML loader; reuses attu-bot.toml."""

import os
from pathlib import Path
from typing import Any, cast

import tomlkit
from pydantic import BaseModel, ValidationError

from attu_models.wiki import WikiBinding


class DatabaseConfig(BaseModel):
    url: str
    name: str


class BridgeConfig(BaseModel):
    secret: str
    bot_url: str = 'http://core:5050'  # compose service name; overridable per env
    replay_window: int = 60
    request_timeout: float = 10.0


class GuildEntry(BaseModel):
    id: int
    role: str


class AuthConfig(BaseModel):
    """attu-server auth material; reads [auth.server] in the shared toml."""

    # bearer tokens accepted by the admin api
    api_keys: list[str] = []


class ServerConfig(BaseModel):
    database: DatabaseConfig
    bridge: BridgeConfig
    auth: AuthConfig = AuthConfig()
    guilds: list[GuildEntry] = []
    welcome_message: str | None = None
    wiki_bindings: dict[str, WikiBinding] = {}


class ServerConfigError(Exception):
    pass


def _wiki_bindings(raw: dict, guilds: list[GuildEntry]) -> dict[str, WikiBinding]:
    primary = next((g for g in guilds if g.role == 'primary'), None)
    auth = raw.get('auth', {})
    try:
        bindings = {name: WikiBinding(endpoint=p['endpoint'], guild_id=p['guild_id']) for name, p in auth.get('wiki_profiles', {}).items()}
    except (AttributeError, KeyError, TypeError, ValidationError):
        raise ServerConfigError('invalid wiki profile binding') from None
    if 'attu' in bindings:
        raise ServerConfigError('attu is a reserved wiki profile')
    if primary and 'wiki' in auth:
        bindings['attu'] = WikiBinding(endpoint=auth['wiki']['endpoint'], guild_id=primary.id)
    return bindings


def load_config(path: Path | None = None) -> ServerConfig:
    """load + validate the shared attu-bot.toml from disk."""
    p = path or Path(os.environ.get('ATTU_CONFIG_FILE', './.secrets/attu-bot.toml')).resolve()
    if not p.exists():
        raise ServerConfigError(f'config file not found: {p}')

    with p.open() as f:
        raw = cast('dict[str, Any]', tomlkit.load(f))

    try:
        guilds = [GuildEntry(**g) for g in raw.get('guilds', [])]
        return ServerConfig(
            database=DatabaseConfig(**raw['database']),
            bridge=BridgeConfig(**raw['bridge']),
            auth=AuthConfig(**raw.get('auth', {}).get('server', {})),
            welcome_message=raw.get('bot', {}).get('welcome_message'),
            guilds=guilds,
            wiki_bindings=_wiki_bindings(raw, guilds),
        )
    except (KeyError, ValidationError) as e:
        raise ServerConfigError(f'invalid config: {e!s}') from e
