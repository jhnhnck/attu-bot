# SPDX-License-Identifier: Apache-2.0
"""nova_core.wiki | wiki feature shim."""

from attu_models.wiki import WikiSettings, permitted
from attu_wiki import WikiClient
from nova_core import __email__, __title__, __version__
from nova_core.client.core import config
from nova_core.wiki.documents import WikiViewDocument
from nova_core.wiki.repositories import WikiViewRepository, wire_wiki_command_repo


_clients: dict[int, WikiClient] = {}


def site(guild_id: int) -> WikiSettings | None:
    if guild_id not in config.authorized_guilds or guild_id not in config.valid_guilds:
        return None
    primary = config.get_guild_by_role('primary')
    full = bool(primary and primary.id == guild_id)
    settings = config.guild(guild_id).wiki
    if settings is None and full and 'attu' in config.wiki_profiles:
        settings = WikiSettings(endpoint=config.wiki_profiles['attu'].endpoint, credentials='attu', activity_reactions=True, update_year=True)
    if settings and permitted(settings, guild_id, config.wiki_profiles, primary=full):
        return settings
    return None


def get_wiki(guild_id: int) -> WikiClient:
    settings = site(guild_id)
    if not settings:
        raise PermissionError('wiki unavailable')
    if guild_id not in _clients:

        def current() -> bool:
            return _clients.get(guild_id) is client and site(guild_id) == settings

        client = WikiClient(endpoint=settings.endpoint, user_agent=f'{__title__}/{__version__} ({__email__})', current=current, writable=bool(settings.credentials))
        client.credentials = settings.credentials
        _clients[guild_id] = client
    return _clients[guild_id]


async def retire(guild_id: int) -> None:
    client = _clients.pop(guild_id, None)
    if client:
        await client.close()


async def close_all() -> None:
    for guild_id in list(_clients):
        await retire(guild_id)


def init_repos(db) -> None:
    wire_wiki_command_repo(db.get_db())


from nova_core.manifest import FeatureManifest  # noqa: E402 - deferred to break circular import: manifest->tasks->nova_year->wiki


manifest = FeatureManifest(name='wiki', document_classes=[WikiViewDocument], repository_classes=[WikiViewRepository])
