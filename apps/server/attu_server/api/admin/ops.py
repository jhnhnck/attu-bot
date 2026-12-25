# SPDX-License-Identifier: Apache-2.0
"""attu_server.api.admin.ops | forwarding routes for bot operational commands."""

from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, StrictBool, ValidationError

from attu_models.permissions import PermissionTargets
from attu_server.api.admin.guilds import _build_guild_slug_map
from attu_server.api.admin.slugs import resolve_guild_id
from attu_server.bridge_client import BridgeClient, BridgeError
from attu_server.config import ServerConfig
from attu_server.deps import get_bridge, get_config


router = APIRouter()

# auditor passes run up to 90s; add margin for bridge latency
_LONG_TIMEOUT = 120.0


# --- request bodies ---


class BackfillChannelBody(BaseModel):
    channel_id: int


class BackfillGuildBody(BaseModel):
    lookback_days: int = 1


class MaintenanceBody(BaseModel):
    resume: StrictBool = False


class PreviewMaintenanceBody(MaintenanceBody):
    dry_run: StrictBool = True


class CcboardPurgeBody(BaseModel):
    message_id: int


class CcboardDryRunBody(BaseModel):
    dry_run: bool = True


class CcboardRecountBody(BaseModel):
    message_id: int | None = None
    dry_run: bool = True


# --- helpers ---


async def _resolve_guild(slug: str, config: ServerConfig, bridge: BridgeClient) -> int:
    slug_map = await _build_guild_slug_map(config, bridge)
    guild_id = resolve_guild_id(slug, slug_map)
    if guild_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='guild not found')
    return guild_id


# --- global ops (no guild) ---


@router.get('/ops/info/version')
async def ops_info_version(
    bridge: Annotated[BridgeClient, Depends(get_bridge)],
) -> Any:
    return await bridge.get_op('/bridge/ops/info/version')


@router.get('/ops/info/scheduler')
async def ops_info_scheduler(
    bridge: Annotated[BridgeClient, Depends(get_bridge)],
) -> Any:
    return await bridge.get_op('/bridge/ops/info/scheduler')


@router.post('/ops/trigger/logo')
async def ops_trigger_logo(
    bridge: Annotated[BridgeClient, Depends(get_bridge)],
) -> Any:
    return await bridge.post_op('/bridge/ops/trigger/logo')


@router.post('/ops/trigger/emoji-sync')
async def ops_trigger_emoji_sync(
    bridge: Annotated[BridgeClient, Depends(get_bridge)],
) -> Any:
    return await bridge.post_op('/bridge/ops/trigger/emoji-sync')


@router.get('/ops/inspect/message')
async def ops_inspect_message(
    guild_id: int,
    channel_id: int,
    message_id: int,
    bridge: Annotated[BridgeClient, Depends(get_bridge)],
) -> Any:
    return await bridge.get_op(
        '/bridge/ops/inspect/message',
        params={'guild_id': guild_id, 'channel_id': channel_id, 'message_id': message_id},
    )


# --- guild-scoped ops ---


@router.post('/ops/{slug}/backfill/channel')
async def ops_backfill_channel(
    slug: str,
    body: BackfillChannelBody,
    config: Annotated[ServerConfig, Depends(get_config)],
    bridge: Annotated[BridgeClient, Depends(get_bridge)],
) -> Any:
    guild_id = await _resolve_guild(slug, config, bridge)
    return await bridge.post_op('/bridge/ops/backfill/channel', {'guild_id': guild_id, 'channel_id': body.channel_id})


@router.post('/ops/{slug}/backfill/guild')
async def ops_backfill_guild(
    slug: str,
    body: BackfillGuildBody,
    config: Annotated[ServerConfig, Depends(get_config)],
    bridge: Annotated[BridgeClient, Depends(get_bridge)],
) -> Any:
    guild_id = await _resolve_guild(slug, config, bridge)
    return await bridge.post_op('/bridge/ops/backfill/guild', {'guild_id': guild_id, 'lookback_days': body.lookback_days})


@router.get('/ops/{slug}/ccboard/backlog')
async def ops_ccboard_backlog(
    slug: str,
    config: Annotated[ServerConfig, Depends(get_config)],
    bridge: Annotated[BridgeClient, Depends(get_bridge)],
) -> Any:
    guild_id = await _resolve_guild(slug, config, bridge)
    return await bridge.get_op('/bridge/ops/ccboard/backlog', params={'guild_id': str(guild_id)}, timeout=90.0)


@router.post('/ops/{slug}/ccboard/regen')
async def ops_ccboard_regen(
    slug: str,
    config: Annotated[ServerConfig, Depends(get_config)],
    bridge: Annotated[BridgeClient, Depends(get_bridge)],
) -> Any:
    guild_id = await _resolve_guild(slug, config, bridge)
    return await bridge.post_op('/bridge/ops/ccboard/regen', {'guild_id': str(guild_id)})


@router.post('/ops/{slug}/ccboard/purge')
async def ops_ccboard_purge(
    slug: str,
    body: CcboardPurgeBody,
    config: Annotated[ServerConfig, Depends(get_config)],
    bridge: Annotated[BridgeClient, Depends(get_bridge)],
) -> Any:
    guild_id = await _resolve_guild(slug, config, bridge)
    return await bridge.post_op('/bridge/ops/ccboard/purge', {'guild_id': guild_id, 'message_id': body.message_id})


@router.post('/ops/{slug}/ccboard/convert')
async def ops_ccboard_convert(
    slug: str,
    body: PreviewMaintenanceBody,
    config: Annotated[ServerConfig, Depends(get_config)],
    bridge: Annotated[BridgeClient, Depends(get_bridge)],
) -> Any:
    guild_id = await _resolve_guild(slug, config, bridge)
    return await _maintenance(bridge, guild_id, 'convert', body)


async def _maintenance(bridge: BridgeClient, guild_id: int, operation: str, body: MaintenanceBody) -> Any:
    payload = {'guild_id': str(guild_id), **body.model_dump()}
    result = await bridge.post_op(f'/bridge/ops/ccboard/{operation}', payload, timeout=3600.0)
    if 'blocked' in result:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=result['blocked'])
    return result


@router.post('/ops/{slug}/ccboard/regen-linked')
async def ops_ccboard_regen_linked(
    slug: str,
    body: MaintenanceBody,
    config: Annotated[ServerConfig, Depends(get_config)],
    bridge: Annotated[BridgeClient, Depends(get_bridge)],
) -> Any:
    guild_id = await _resolve_guild(slug, config, bridge)
    return await _maintenance(bridge, guild_id, 'regen-linked', body)


@router.post('/ops/{slug}/ccboard/status')
async def ops_ccboard_status(
    slug: str,
    config: Annotated[ServerConfig, Depends(get_config)],
    bridge: Annotated[BridgeClient, Depends(get_bridge)],
) -> Any:
    guild_id = await _resolve_guild(slug, config, bridge)
    return await _maintenance(bridge, guild_id, 'status', MaintenanceBody())


@router.post('/ops/{slug}/ccboard/recover')
async def ops_ccboard_recover(
    slug: str,
    body: PreviewMaintenanceBody,
    config: Annotated[ServerConfig, Depends(get_config)],
    bridge: Annotated[BridgeClient, Depends(get_bridge)],
) -> Any:
    guild_id = await _resolve_guild(slug, config, bridge)
    return await _maintenance(bridge, guild_id, 'recover', body)


@router.post('/ops/{slug}/ccboard/cleanup')
async def ops_ccboard_cleanup(
    slug: str,
    body: CcboardDryRunBody,
    config: Annotated[ServerConfig, Depends(get_config)],
    bridge: Annotated[BridgeClient, Depends(get_bridge)],
) -> Any:
    guild_id = await _resolve_guild(slug, config, bridge)
    return await bridge.post_op(
        '/bridge/ops/ccboard/cleanup',
        {'guild_id': guild_id, 'dry_run': body.dry_run},
        timeout=_LONG_TIMEOUT,
    )


@router.post('/ops/{slug}/ccboard/recount')
async def ops_ccboard_recount(
    slug: str,
    body: CcboardRecountBody,
    config: Annotated[ServerConfig, Depends(get_config)],
    bridge: Annotated[BridgeClient, Depends(get_bridge)],
) -> Any:
    guild_id = await _resolve_guild(slug, config, bridge)
    return await bridge.post_op(
        '/bridge/ops/ccboard/recount',
        {'guild_id': str(guild_id), 'message_id': str(body.message_id) if body.message_id is not None else None, 'dry_run': body.dry_run},
        timeout=_LONG_TIMEOUT,
    )


@router.get('/ops/{slug}/ccboard/duplicates')
async def ops_ccboard_duplicates(
    slug: str,
    config: Annotated[ServerConfig, Depends(get_config)],
    bridge: Annotated[BridgeClient, Depends(get_bridge)],
) -> Any:
    guild_id = await _resolve_guild(slug, config, bridge)
    try:
        return await bridge.get_op('/bridge/ops/ccboard/duplicates', params={'guild_id': str(guild_id)}, timeout=120.0)
    except (BridgeError, httpx.HTTPError) as err:
        raise HTTPException(status_code=502, detail='ccboard duplicate audit unavailable') from err


class DuplicateRemovalBody(BaseModel, extra='forbid'):
    confirm: StrictBool
    revision: str = Field(pattern='^[a-f0-9]{64}$')


@router.post('/ops/{slug}/ccboard/duplicates')
async def ops_ccboard_remove_duplicates(
    slug: str,
    body: DuplicateRemovalBody,
    config: Annotated[ServerConfig, Depends(get_config)],
    bridge: Annotated[BridgeClient, Depends(get_bridge)],
) -> Any:
    guild_id = await _resolve_guild(slug, config, bridge)
    if not body.confirm:
        raise HTTPException(status_code=409, detail='duplicate removal requires confirmation')
    try:
        result = await bridge.post_op('/bridge/ops/ccboard/duplicates', {'guild_id': str(guild_id), **body.model_dump()}, timeout=3600.0)
    except (BridgeError, httpx.HTTPError) as err:
        raise HTTPException(status_code=502, detail='check duplicate report before retrying') from err
    if 'blocked' in result:
        raise HTTPException(status_code=409, detail=result['blocked'])
    return result


@router.get('/ops/{slug}/ccboard/reactions')
async def ops_ccboard_reactions(
    slug: str,
    message_id: int,
    config: Annotated[ServerConfig, Depends(get_config)],
    bridge: Annotated[BridgeClient, Depends(get_bridge)],
) -> Any:
    guild_id = await _resolve_guild(slug, config, bridge)
    return await bridge.get_op(
        '/bridge/ops/ccboard/reactions',
        params={'guild_id': guild_id, 'message_id': message_id},
    )


@router.post('/ops/{slug}/trigger/year-links')
async def ops_trigger_year_links(
    slug: str,
    config: Annotated[ServerConfig, Depends(get_config)],
    bridge: Annotated[BridgeClient, Depends(get_bridge)],
) -> Any:
    guild_id = await _resolve_guild(slug, config, bridge)
    return await bridge.post_op('/bridge/ops/trigger/year-links', {'guild_id': guild_id})


def _validate_permission_preview(body: dict[str, Any], guild_id: str) -> None:
    if body.keys() - {'preview'}:
        raise HTTPException(status_code=422, detail='expected an optional preview object')
    if 'preview' in body:
        preview = PermissionTargets.model_validate(body['preview'])
        if preview.guild_id != guild_id:
            raise HTTPException(status_code=400, detail='preview belongs to another guild')


@router.post('/ops/{slug}/retention')
async def retention_inventory(
    slug: str,
    config: Annotated[ServerConfig, Depends(get_config)],
    bridge: Annotated[BridgeClient, Depends(get_bridge)],
) -> Any:
    guild_id = await _resolve_guild(slug, config, bridge)
    try:
        return await bridge.post_op('/bridge/ops/retention', {'guild_id': str(guild_id)})
    except (BridgeError, httpx.HTTPError) as exc:
        raise HTTPException(status_code=503, detail='retention inventory unavailable for this guild') from exc


@router.post('/ops/{slug}/permissions')
async def guild_permissions(
    slug: str,
    config: Annotated[ServerConfig, Depends(get_config)],
    bridge: Annotated[BridgeClient, Depends(get_bridge)],
    body: dict[str, Any],
) -> Any:
    try:
        guild_id = str(await _resolve_guild(slug, config, bridge))
        _validate_permission_preview(body, guild_id)
        return await bridge.post_op('/bridge/ops/permissions', {'guild_id': guild_id, **body})
    except ValidationError as err:
        raise HTTPException(status_code=422, detail='invalid permission preview. use string IDs and known targets') from err
    except (BridgeError, httpx.HTTPError) as err:
        if isinstance(err, httpx.HTTPStatusError) and err.response.status_code == 503:
            raise HTTPException(status_code=503, detail='guild is not ready for a permission audit') from err
        raise HTTPException(status_code=502, detail='guild permission audit unavailable') from err


@router.get('/ops/{slug}/info/year-stats')
async def ops_info_year_stats(
    slug: str,
    config: Annotated[ServerConfig, Depends(get_config)],
    bridge: Annotated[BridgeClient, Depends(get_bridge)],
) -> Any:
    guild_id = await _resolve_guild(slug, config, bridge)
    return await bridge.get_op('/bridge/ops/info/year-stats', params={'guild_id': guild_id})


@router.get('/ops/{slug}/info/epoch')
async def ops_info_epoch(
    slug: str,
    config: Annotated[ServerConfig, Depends(get_config)],
    bridge: Annotated[BridgeClient, Depends(get_bridge)],
) -> Any:
    guild_id = await _resolve_guild(slug, config, bridge)
    return await bridge.get_op('/bridge/ops/info/epoch', params={'guild_id': guild_id})
