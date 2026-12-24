# SPDX-License-Identifier: Apache-2.0
"""attu_server.api.admin.config_routes | guild config get/set via dot-path key."""

from datetime import datetime
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ValidationError

from attu_models.connection import MongoStorage
from attu_models.documents import GregorianCalendar, GuildConfigDocument, MessageIntake
from attu_models.personalities import PROFILES, templates
from attu_models.repositories import ConfigRepository
from attu_models.wiki import WikiSettings, permitted
from attu_server.api.admin.guilds import _build_guild_slug_map
from attu_server.api.admin.slugs import make_slug_map, resolve_guild_id
from attu_server.bridge_client import BridgeClient, BridgeError
from attu_server.config import ServerConfig
from attu_server.deps import get_bridge, get_config, get_storage


router = APIRouter()

# terminal field name suffixes that trigger channel/role slug resolution
_CHANNEL_SUFFIXES = ('_channel', '_id')
_ROLE_SUFFIXES = ('_role',)


def _owned_id(raw: Any, items: dict[str, dict[str, Any]], *, allow_zero: bool = True) -> int:
    if isinstance(raw, bool) or not isinstance(raw, (str, int)):
        raise HTTPException(status_code=422, detail='expected a channel or role slug or ID')
    if allow_zero and str(raw) == '0':
        return 0
    if str(raw) in items:
        return int(items[str(raw)]['id'])
    if any(str(item['id']) == str(raw) for item in items.values()):
        return int(raw)
    raise HTTPException(status_code=422, detail='channel or role must belong to the selected guild')


async def _resolve_snowflake(key: str, raw_value: Any, guild_id: int, bridge: BridgeClient) -> Any:
    section, _, terminal = key.partition('.')
    if key == section and section in {'channels', 'roles', 'ccboard', 'starboard'}:
        if not isinstance(raw_value, dict):
            raise HTTPException(status_code=422, detail='expected a configuration object')
        return {field: await _resolve_snowflake(f'{section}.{field}', value, guild_id, bridge) for field, value in raw_value.items()}
    is_role = section == 'roles' or terminal.endswith(_ROLE_SUFFIXES)
    if not (is_role or section == 'channels' or terminal.endswith(_CHANNEL_SUFFIXES)):
        return raw_value
    try:
        items = await (bridge.get_guild_roles(guild_id) if is_role else bridge.get_guild_channels(guild_id))
    except (BridgeError, httpx.HTTPError) as exc:
        raise HTTPException(status_code=503, detail='could not verify guild destinations') from exc
    item_map = make_slug_map(items)
    if key in {'channels.lore_channels', 'channels.canon_channels'}:
        if not isinstance(raw_value, list):
            raise HTTPException(status_code=422, detail='expected a list of guild channels')
        return [_owned_id(value, item_map, allow_zero=False) for value in raw_value]
    return _owned_id(raw_value, item_map)


def _traverse(doc: GuildConfigDocument, segments: list[str]) -> Any:
    """walk dot-path segments on a GuildConfigDocument.

    checks model_fields at each BaseModel level; dict keys are an open key space.
    raises 422 if a model-level segment name is not in model_fields.
    note: GuildConfigDocument sub-fields (channels, epoch, roles, etc.) are all plain
    dicts, so model_fields validation only binds at depth 1 (the top-level document).
    """
    current: Any = doc
    for seg in segments:
        if isinstance(current, BaseModel):
            if not hasattr(current, seg) or seg not in current.model_fields:
                raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f'unknown key: {seg!r}')
            current = getattr(current, seg)
        elif isinstance(current, dict):
            current = current.get(seg)
        else:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f'cannot traverse into {type(current).__name__} at {seg!r}')
    return current


class ConfigPatch(BaseModel):
    value: Any


@router.get('/guilds/{slug}/config/{key}')
async def get_guild_config(
    slug: str,
    key: str,
    config: Annotated[ServerConfig, Depends(get_config)],
    bridge: Annotated[BridgeClient, Depends(get_bridge)],
    storage: Annotated[MongoStorage, Depends(get_storage)],
) -> dict[str, Any]:
    slug_map = await _build_guild_slug_map(config, bridge)
    guild_id = resolve_guild_id(slug, slug_map)
    if guild_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='guild not found')

    repo = ConfigRepository(storage.get_db())
    doc = await repo.get_guild(guild_id)
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='guild config not found')

    segments = key.split('.')
    if key == 'profiles':
        selected = doc.profile or ('attu' if slug_map[slug]['role'] == 'primary' else 'default')
        profiles = {name: templates(name, {}) for name in PROFILES}
        effective = templates(selected, doc.messages)
        if selected == 'attu' and doc.profile is None and 'welcome' not in doc.messages and config.welcome_message:
            effective['welcome'] = config.welcome_message.replace('{mention}', '{user}')
        return {'key': key, 'value': {'selected': selected, 'profiles': profiles, 'effective': effective}}
    value = _traverse(doc, segments)
    return {'key': key, 'value': value}


async def _check_retention(key: str, value: Any, guild_id: int, bridge: BridgeClient) -> None:
    if key != 'retention' or value != '30/90':
        return
    try:
        report = await bridge.post_op('/bridge/ops/retention', {'guild_id': str(guild_id), 'check_review': True})
    except (BridgeError, httpx.HTTPError) as exc:
        raise HTTPException(status_code=503, detail='cannot verify retention inventory') from exc
    if report.get('guild_id') != str(guild_id) or report.get('reviewed') is not True:
        raise HTTPException(status_code=409, detail='configure restricted logs and review guild retention first')


async def _check_intake(key: str, value: Any, guild_id: int, bridge: BridgeClient) -> None:
    if key.split('.', 1)[0] != 'intake':
        return
    if key != 'intake':
        raise HTTPException(status_code=422, detail='set intake.enabled and intake.excluded together using config set intake')
    try:
        policy = MessageIntake.model_validate(value)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail='intake requires enabled (boolean) and excluded (list of channel ID strings)') from exc
    try:
        await _verify_intake_access(policy, guild_id, bridge)
    except (BridgeError, httpx.HTTPError) as exc:
        raise HTTPException(status_code=503, detail='could not verify guild access') from exc


async def _verify_intake_access(policy: MessageIntake, guild_id: int, bridge: BridgeClient) -> None:
    if policy.excluded:
        channels = await bridge.get_guild_channels(guild_id)
        if set(policy.excluded) - {str(channel['id']) for channel in channels}:
            raise HTTPException(status_code=422, detail='excluded channels must belong to this guild')
    if policy.enabled:
        report = await bridge.post_op('/bridge/ops/permissions', {'guild_id': str(guild_id), 'intake_excluded': policy.excluded})
        if report.get('guild_id') != str(guild_id) or report.get('ok') is not True:
            raise HTTPException(status_code=409, detail='intake blocked, check guild permissions and exclusions')


def _check_wiki(key: str, body: ConfigPatch, guild_id: int, config: ServerConfig, *, primary: bool) -> None:
    if key.partition('.')[0] == 'wiki':
        if key != 'wiki':
            raise HTTPException(status_code=422, detail='set the complete wiki configuration')
        if body.value is not None:
            try:
                settings = WikiSettings.model_validate(body.value)
            except ValidationError:
                raise HTTPException(status_code=422, detail='invalid wiki configuration') from None
            if not permitted(settings, guild_id, config.wiki_bindings, primary=primary):
                raise HTTPException(status_code=422, detail='wiki installation or credentials unavailable for this guild')
            body.value = settings.model_dump()


def _check_calendar(key: str, body: ConfigPatch, doc: GuildConfigDocument, role: str):
    if key.partition('.')[0] == 'gregorian':
        if key != 'gregorian' or role != 'secondary':
            raise HTTPException(status_code=422, detail='set the full calendar for a secondary guild')
        try:
            calendar = GregorianCalendar.model_validate(body.value)
        except ValidationError:
            raise HTTPException(status_code=422, detail='invalid Gregorian settings') from None
        if doc.gregorian and calendar != doc.gregorian:
            raise HTTPException(status_code=409, detail='calendar already configured')
        if not doc.gregorian and calendar.initial_year != datetime.now(calendar.zone).year:
            raise HTTPException(status_code=422, detail='initialize with the current local year')
    protected = key.partition('.')[0] == 'epoch' or key in {'channels', 'users'}
    manual = (key == 'channels.year_links' and body.value != 0) or (key == 'users.markers' and body.value != [])
    if doc.gregorian and (protected or manual):
        raise HTTPException(status_code=409, detail='calendar is automatic')


@router.patch('/guilds/{slug}/config/{key}')
async def patch_guild_config(
    slug: str,
    key: str,
    body: ConfigPatch,
    config: Annotated[ServerConfig, Depends(get_config)],
    bridge: Annotated[BridgeClient, Depends(get_bridge)],
    storage: Annotated[MongoStorage, Depends(get_storage)],
) -> dict[str, Any]:
    slug_map = await _build_guild_slug_map(config, bridge)
    guild_id = resolve_guild_id(slug, slug_map)
    if guild_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='guild not found')

    repo = ConfigRepository(storage.get_db())
    doc = await repo.get_guild(guild_id)
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='guild config not found')

    segments = key.split('.')
    _check_calendar(key, body, doc, slug_map[slug]['role'])
    _check_wiki(key, body, guild_id, config, primary=slug_map[slug]['role'] == 'primary')
    await _check_intake(key, body.value, guild_id, bridge)
    await _check_retention(key, body.value, guild_id, bridge)

    # the first per-user edit can precede the display_names map in stored guilds
    message_key = len(segments) == 2 and segments[0] == 'messages'
    if message_key:
        if segments[1] not in PROFILES['default']:
            raise HTTPException(status_code=422, detail='unknown message key')
    elif len(segments) == 3 and segments[:2] == ['ccboard', 'display_names']:
        _traverse(doc, segments[:2])
    else:
        _traverse(doc, segments)

    resolved: Any = await _resolve_snowflake(key, body.value, guild_id, bridge)

    # reconstruct doc data without mutating the existing doc
    doc_data = doc.model_dump()
    node = doc_data
    for seg in segments[:-1]:
        if not isinstance(node, dict):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f'cannot traverse: {seg!r}')
        node = node.setdefault(seg, {})
    if message_key and resolved is None:
        node.pop(segments[-1], None)
    else:
        node[segments[-1]] = resolved

    _validate_patch(doc_data, key, primary=slug_map[slug]['role'] == 'primary')
    if message_key and resolved is None:
        await repo.reset_message(guild_id, segments[1])
    else:
        await repo.update_guild_field(guild_id, key, resolved)
    await bridge.invalidate_guild_cache(guild_id)
    await bridge.trigger_reload('guild', guild_id)

    return {'key': key, 'value': resolved}


def _validate_patch(doc_data: dict, key: str, *, primary: bool) -> None:
    if not primary:
        if key == 'eggs' and doc_data['eggs'] is True:
            raise HTTPException(status_code=422, detail='eggs require the primary guild')
        if key.partition('.')[0] == 'starboard' and isinstance(doc_data['starboard'], dict) and doc_data['starboard'].get('enabled'):
            raise HTTPException(status_code=422, detail='starboard requires the primary guild')
    try:
        GuildConfigDocument.model_validate(doc_data)
    except ValidationError as exc:
        if key.startswith('ccboard.migration_overrides'):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='invalid ccboard.migration_overrides, use string IDs, expected_post_id and a correction or a direct merge') from exc
        if key.startswith('ccboard.display_names'):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='ccboard.display_names must map user ID strings to nonblank single-line names up to 80 characters') from exc
        if key.startswith('ccboard.account_links'):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='ccboard.account_links must map alternate ID strings directly to primary ID strings without chains or self-links') from exc
        if key == 'ccboard.negative_threshold':
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='ccboard.negative_threshold must be a negative integer or null') from exc
        if any(error['loc'][:1] == ('ccboard',) for error in exc.errors()):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='invalid ccboard configuration, check display_names, account_links, negative_threshold, migration_overrides, migration_exclusions, shared_credit_bots and standalone_bot_posts') from exc
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='invalid guild configuration') from exc
