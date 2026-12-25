# SPDX-License-Identifier: Apache-2.0
"""nova_core.bridge.router | bridge endpoints + uvicorn task launcher."""

import asyncio
from typing import Any, Literal

import structlog
from fastapi import APIRouter, Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field, StrictBool

from attu_models.permissions import PermissionTargets, Snowflake
from nova_core import __config_version__, __schema__
from nova_core.bridge import discord_integration as di
from nova_core.bridge.hmac import verify
from nova_core.client import retention
from nova_core.client.core import bot, config


logger = structlog.stdlib.get_logger(__name__)


# --- request models ---


class CacheInvalidateRequest(BaseModel):
    guild_id: int


class ReloadRequest(BaseModel):
    signal_type: Literal['guild', 'theme', 'system']
    guild_id: int | None = None


class UserLookupRequest(BaseModel):
    user_ids: list[int]


# --- routers ---

# signed: every endpoint here requires a valid x-bridge-signature
signed = APIRouter(prefix='/bridge', dependencies=[Depends(verify)])

# unsigned: only /bridge/health, used by compose healthcheck
unsigned = APIRouter(prefix='/bridge')


@unsigned.get('/health')
async def health() -> dict[str, Any]:
    """liveness probe; reports schema versions for compose's healthcheck-gated server boot."""
    return {
        'status': 'ok',
        'schema': __schema__,
        'config_version': __config_version__,
        'bot_ready': getattr(bot, '_bot_initialized', False),
    }


@signed.get('/guilds/{guild_id}/channels')
async def get_channels(guild_id: int) -> dict[str, Any]:
    result = await di.get_guild_channels(guild_id)
    if result is None:
        raise HTTPException(status_code=502, detail='discord channel lookup failed')
    return {'channels': result}


@signed.get('/guilds/{guild_id}/roles')
async def get_roles(guild_id: int) -> dict[str, Any]:
    result = await di.get_guild_roles(guild_id)
    if result is None:
        raise HTTPException(status_code=502, detail='discord role lookup failed')
    return {'roles': result}


@signed.get('/guilds/{guild_id}/info')
async def get_info(guild_id: int) -> dict[str, Any]:
    result = await di.get_guild_info(guild_id)
    if result is None:
        raise HTTPException(status_code=502, detail='discord guild info lookup failed')
    return result


@signed.get('/users/{user_id}')
async def get_user(user_id: int) -> dict[str, Any]:
    result = await di.get_user_info(user_id)
    if result is None:
        raise HTTPException(status_code=502, detail='discord user lookup failed')
    return result


@signed.post('/users/lookup')
async def lookup_users(req: UserLookupRequest) -> dict[str, Any]:
    return {'users': await di.get_users_info(req.user_ids)}


@signed.post('/cache/invalidate')
async def invalidate_cache(req: CacheInvalidateRequest) -> dict[str, Any]:
    di.invalidate_guild_cache(req.guild_id)
    return {'success': True}


@signed.post('/reload')
async def reload_config(req: ReloadRequest) -> dict[str, Any]:
    """handle config reloads synchronously from the bridge server."""
    if req.signal_type == 'guild':
        if req.guild_id is None:
            raise HTTPException(status_code=400, detail='guild_id required for guild reload')
        logger.info(f'reloading guild config for {req.guild_id} (bridge-triggered)')
        success = await config.load_guild(req.guild_id)
        if not success:
            raise HTTPException(status_code=500, detail='guild reload failed validation')
        if bot._bot_initialized:
            from nova_core.client.menus import menus
            from nova_core.tasks.gregorian import gregorian_task

            gregorian_task.request_wake()
            try:
                await menus.sync()
            except Exception as exc:
                logger.exception('guild command sync failed after reload')
                raise HTTPException(status_code=503, detail='settings loaded but command sync failed') from exc

    elif req.signal_type == 'theme':
        logger.info('reloading theme config (bridge-triggered)')
        success = await config.load_theme()
        if not success:
            raise HTTPException(status_code=500, detail='theme reload failed validation')

        # local imports avoid circular dependency with tasks/__init__.py
        from nova_core.tasks.logo_update import logo_update_task
        from nova_core.tasks.scheduler import scheduler

        scheduler.add_job(logo_update_task.run(), 'LogoUpdate', 'immediate')
        logger.info('triggered immediate logo update from theme reload')

    elif req.signal_type == 'system':
        logger.info('reloading system globals (bridge-triggered)')
        await config.load_globals()

    return {'success': True, 'signal_type': req.signal_type}


# --- ops: request models ---


class BackfillChannelRequest(BaseModel):
    guild_id: int
    channel_id: int


class BackfillGuildRequest(BaseModel):
    guild_id: int
    lookback_days: int = 1


class GuildIdRequest(BaseModel):
    guild_id: int


class MaintenanceRequest(BaseModel):
    guild_id: str
    resume: StrictBool = False


class PreviewMaintenanceRequest(MaintenanceRequest):
    dry_run: StrictBool = True


class CcboardPurgeRequest(BaseModel):
    guild_id: int
    message_id: int


class CcboardCleanupRequest(BaseModel):
    guild_id: int
    dry_run: bool = True


class CcboardRecountRequest(BaseModel):
    guild_id: int
    message_id: int | None = None
    dry_run: bool = True


class TriggerYearLinksRequest(BaseModel):
    guild_id: int


# --- ops: backfill ---


@signed.post('/ops/backfill/channel')
async def ops_backfill_channel(req: BackfillChannelRequest) -> dict[str, Any]:
    from nova_core.commands.fix import job_backfill_channel
    from nova_core.tasks import scheduler

    scheduler.add_job(job_backfill_channel(req.channel_id, req.guild_id), 'Job', 'backfill_channel', req.channel_id)
    logger.info(f'ops: scheduled backfill_channel ch={req.channel_id} guild={req.guild_id}')
    return {'scheduled': True, 'channel_id': req.channel_id}


@signed.post('/ops/backfill/guild')
async def ops_backfill_guild(req: BackfillGuildRequest) -> dict[str, Any]:
    from datetime import timedelta

    from nova_core.commands.fix import job_reconcile_guild
    from nova_core.tasks import scheduler

    lookback = timedelta(days=req.lookback_days) if req.lookback_days > 0 else None
    scheduler.add_job(job_reconcile_guild(req.guild_id, lookback=lookback), 'Job', 'backfill_guild')
    logger.info(f'ops: scheduled backfill_guild guild={req.guild_id} lookback_days={req.lookback_days}')
    return {'scheduled': True}


# --- ops: ccboard ---


@signed.post('/ops/ccboard/regen')
async def ops_ccboard_regen(req: GuildIdRequest) -> dict[str, Any]:
    from nova_core import ccboard

    if ccboard._entry_repo is None:
        raise HTTPException(status_code=503, detail='ccboard entry repo not initialized')
    affected = await ccboard._entry_repo.mark_all_dirty(req.guild_id)
    logger.info(f'ops: ccboard_regen guild={req.guild_id} affected={affected}')
    return {'affected': affected}


@signed.post('/ops/ccboard/purge')
async def ops_ccboard_purge(req: CcboardPurgeRequest) -> dict[str, Any]:
    import time

    from nova_core import ccboard

    if ccboard._entry_repo is None or ccboard._reaction_repo is None:
        raise HTTPException(status_code=503, detail='ccboard repos not initialized')

    entry = await ccboard._entry_repo.get(req.message_id)
    if entry is None:
        entry = await ccboard._entry_repo.get_by_starboard_message(req.message_id)
    if entry is None:
        entry = await ccboard._entry_repo.get_by_display_message(req.message_id)
    if entry is None or entry.guild_id != req.guild_id or req.guild_id not in config.authorized_guilds:
        raise HTTPException(status_code=404, detail='no ccboard entry for this guild')

    deleted_post = False
    if entry.starboard_message_id:
        try:
            guild_cfg = config.guild(req.guild_id)
            cc_channel = bot.get_channel(guild_cfg.ccboard.channel_id)
            if cc_channel:
                await cc_channel.get_partial_message(entry.starboard_message_id).delete()
                deleted_post = True
        except Exception as err:
            logger.warning(f'ops ccboard_purge: could not delete post {entry.starboard_message_id}: {err}')

    now = int(time.time())
    await ccboard._reaction_repo.soft_delete_all_for_message(entry.message_id, now=now)
    if retention.active(req.guild_id):
        await retention.original_deleted(req.guild_id, [entry.message_id])
    else:
        await ccboard._entry_repo.delete(entry.message_id)

    logger.info(f'ops: ccboard_purge msg={entry.message_id} guild={req.guild_id} deleted_post={deleted_post}')
    return {'purged': True, 'message_id': entry.message_id, 'deleted_post': deleted_post}


async def _maintenance(req: MaintenanceRequest, operation: Literal['convert', 'linked', 'recover', 'status']) -> dict[str, Any]:
    from nova_core.ccboard import maintenance
    from nova_core.ccboard.migration import ConversionBlockedError, convert_guild
    from nova_core.config import UnauthorizedGuild

    if not req.guild_id.isdecimal() or len(req.guild_id) > 20:
        raise HTTPException(status_code=400, detail='invalid guild id')
    guild_id = int(req.guild_id)
    try:
        if operation == 'status':
            return await maintenance.status(guild_id)
        if operation == 'recover' and isinstance(req, PreviewMaintenanceRequest):
            return await maintenance.start(guild_id, operation, resume=req.resume, dry_run=req.dry_run)
        if isinstance(req, PreviewMaintenanceRequest) and req.dry_run:
            if req.resume:
                return {'blocked': 'resume requires confirmation'}
            return {'dry_run': True, 'stats': await convert_guild(guild_id)}
        return {'dry_run': False, **await maintenance.start(guild_id, operation, resume=req.resume)}
    except UnauthorizedGuild as err:
        raise HTTPException(status_code=404, detail='guild unavailable') from err
    except ConversionBlockedError as err:
        logger.warning(f'ccboard maintenance blocked for guild {guild_id}', exc_info=True)
        return {'blocked': err.reason}


@signed.post('/ops/ccboard/convert')
async def ops_ccboard_convert(req: PreviewMaintenanceRequest) -> dict[str, Any]:
    return await _maintenance(req, 'convert')


@signed.post('/ops/ccboard/regen-linked')
async def ops_ccboard_regen_linked(req: MaintenanceRequest) -> dict[str, Any]:
    return await _maintenance(req, 'linked')


@signed.post('/ops/ccboard/status')
async def ops_ccboard_status(req: MaintenanceRequest) -> dict[str, Any]:
    return await _maintenance(req, 'status')


@signed.post('/ops/ccboard/recover')
async def ops_ccboard_recover(req: PreviewMaintenanceRequest) -> dict[str, Any]:
    return await _maintenance(req, 'recover')


@signed.post('/ops/ccboard/cleanup')
async def ops_ccboard_cleanup(req: CcboardCleanupRequest) -> dict[str, Any]:
    from nova_core.ccboard.auditor import auditor_task

    result = await auditor_task.cleanup_orphans(req.guild_id, dry_run=req.dry_run)
    return {'summary': result.summary, 'mutated': result.mutated, 'dry_run': result.dry_run, 'details': result.details}


@signed.post('/ops/ccboard/recount')
async def ops_ccboard_recount(req: CcboardRecountRequest) -> dict[str, Any]:
    from nova_core.ccboard.auditor import auditor_task

    if req.message_id is not None:
        result = await auditor_task.reconcile_entry(req.guild_id, req.message_id, dry_run=req.dry_run)
    else:
        result = await auditor_task.reconcile_guild(req.guild_id, dry_run=req.dry_run)
    return {'summary': result.summary, 'mutated': result.mutated, 'dry_run': result.dry_run, 'details': result.details}


class DuplicateRemovalRequest(BaseModel, extra='forbid'):
    guild_id: Snowflake
    confirm: StrictBool
    revision: str = Field(pattern='^[a-f0-9]{64}$')


def _check_board_guild(guild_id: int) -> None:
    from nova_core import ccboard

    if guild_id not in config.authorized_guilds:
        raise HTTPException(status_code=404, detail='guild not found')
    if not bot.user or guild_id not in config.valid_guilds or ccboard._entry_repo is None or ccboard._reaction_repo is None:
        raise HTTPException(status_code=503, detail='ccboard unavailable')


@signed.get('/ops/ccboard/backlog')
async def ops_ccboard_backlog(guild_id: Snowflake) -> dict[str, int | bool]:
    from nova_core.ccboard.manager import backlog

    _check_board_guild(int(guild_id))
    return await backlog(int(guild_id))


@signed.get('/ops/ccboard/duplicates')
async def ops_ccboard_duplicates(guild_id: Snowflake) -> dict[str, Any]:
    from nova_core.ccboard.auditor import duplicate_report

    _check_board_guild(int(guild_id))
    return await duplicate_report(config.guild(int(guild_id)), bot.user.id)


@signed.post('/ops/ccboard/duplicates')
async def ops_ccboard_remove_duplicates(req: DuplicateRemovalRequest) -> dict[str, Any]:
    from nova_core.ccboard.duplicates import remove_duplicates
    from nova_core.ccboard.migration import ConversionBlockedError

    _check_board_guild(int(req.guild_id))
    if not req.confirm:
        return {'blocked': 'duplicate removal requires confirmation'}
    try:
        return await remove_duplicates(config.guild(int(req.guild_id)), req.revision)
    except ConversionBlockedError as err:
        logger.warning(f'ccboard duplicate removal blocked for guild {req.guild_id}', exc_info=True)
        return {'blocked': err.reason}


@signed.get('/ops/ccboard/reactions')
async def ops_ccboard_reactions(guild_id: int, message_id: int) -> dict[str, Any]:
    from nova_core import ccboard

    if ccboard._entry_repo is None or ccboard._reaction_repo is None:
        raise HTTPException(status_code=503, detail='ccboard repos not initialized')

    entry = await ccboard._entry_repo.get(message_id)
    if entry is None:
        entry = await ccboard._entry_repo.get_by_starboard_message(message_id)
    if entry is None:
        entry = await ccboard._entry_repo.get_by_display_message(message_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f'no ccboard entry for {message_id}')

    reactions = await ccboard._reaction_repo.list_for_message(entry.message_id, include_removed=True)
    rows = [
        {
            'user_id': str(r.user_id),
            'emoji_str': r.emoji_str,
            'point_value': r.point_value,
            'is_super': r.is_super,
            'removed': r.removed,
            'reacted_at': r.reacted_at,
            'removed_at': r.removed_at,
            'last_recounted_at': r.last_recounted_at,
        }
        for r in reactions
    ]
    return {'message_id': str(entry.message_id), 'reactions': rows}


# --- ops: triggers ---


@signed.post('/ops/trigger/logo')
async def ops_trigger_logo() -> dict[str, Any]:
    from nova_core.tasks.logo_update import logo_update_task
    from nova_core.tasks.scheduler import scheduler

    scheduler.add_job(logo_update_task.run(), 'LogoUpdate', 'immediate')
    logger.info('ops: scheduled logo update')
    return {'scheduled': True}


@signed.post('/ops/trigger/year-links')
async def ops_trigger_year_links(req: TriggerYearLinksRequest) -> dict[str, Any]:
    from nova_core.tasks import scheduler
    from nova_core.tasks.nova_year import job_construct_year_links

    if (cfg := config.guilds.get(req.guild_id)) and cfg.gregorian:
        raise HTTPException(status_code=409, detail='year links are disabled')
    scheduler.add_job(job_construct_year_links(req.guild_id), 'Job', 'construct_year_links')
    logger.info(f'ops: scheduled year_links guild={req.guild_id}')
    return {'scheduled': True}


@signed.post('/ops/trigger/emoji-sync')
async def ops_trigger_emoji_sync() -> dict[str, Any]:
    from nova_core.eggs.emojis import sync_host

    host = config.emoji_host()
    guild = bot.get_guild(host) if host else None
    if guild is None:
        raise HTTPException(status_code=404, detail='emoji host not in cache')
    return await sync_host(guild)


# --- ops: info ---


@signed.get('/ops/info/version')
async def ops_info_version() -> dict[str, Any]:
    from platform import freedesktop_os_release as os_release
    from platform import python_version

    from nova_core import __build_time__, __schema__, __title__, __version__

    distro_info = os_release()
    return {
        'title': __title__,
        'version': __version__,
        'schema': __schema__,
        'build_time': __build_time__,
        'python': python_version(),
        'distro': f'{distro_info["ID"].capitalize()} {distro_info["VERSION_ID"]}',
    }


class RetentionRequest(BaseModel):
    guild_id: Snowflake
    check_review: StrictBool = False


@signed.post('/ops/retention')
async def ops_retention(req: RetentionRequest) -> dict[str, Any]:
    guild_id = int(req.guild_id)
    if not bot._bot_initialized or not retention.eligible(guild_id):
        raise HTTPException(status_code=403, detail='retention requires the initialized secondary guild')
    if req.check_review:
        return {'guild_id': req.guild_id, 'reviewed': retention.reviewed(guild_id)}
    return await retention.inventory(guild_id)


class GuildPermissionRequest(BaseModel):
    guild_id: Snowflake
    preview: PermissionTargets | None = None
    intake_excluded: list[Snowflake] | None = None


@signed.post('/ops/permissions')
async def ops_permissions(req: GuildPermissionRequest) -> dict[str, Any]:
    from nova_core.bridge.permissions import audit_permissions, configured_targets

    if int(req.guild_id) not in config.authorized_guilds:
        raise HTTPException(status_code=404, detail='guild not found')
    guild_id = int(req.guild_id)
    if req.preview and req.preview.guild_id != req.guild_id:
        raise HTTPException(status_code=400, detail='preview belongs to another guild')
    if not bot._bot_initialized or not bot.is_ready() or guild_id not in config.valid_guilds:
        raise HTTPException(status_code=503, detail='guild is not ready')
    guild = bot.get_guild(guild_id)
    if guild is None or guild.id != guild_id:
        raise HTTPException(status_code=503, detail='guild unavailable')
    cfg = config.guild(guild_id)
    primary = config.get_guild_by_role('primary')
    host = config.emoji_host()
    targets = req.preview or configured_targets(cfg, primary=primary is not None and primary.id == guild_id, emoji_host=host == guild_id)
    if req.intake_excluded is not None:
        targets.excluded = req.intake_excluded
    report = await audit_permissions(guild, targets, current_config=None if req.preview else cfg)
    report['preview'] = req.preview is not None
    return report


@signed.get('/ops/info/year-stats')
async def ops_info_year_stats(guild_id: int) -> dict[str, Any]:
    from nova_core.client.calendar import get_year_span, get_year_status

    elapsed_days, current_year = get_year_status(guild=guild_id)
    year_span = await get_year_span(current_year, guild=guild_id)
    guild_cfg = config.guild(guild_id)
    recorded = None
    if guild_cfg.gregorian:
        from nova_core.client.years import Year

        recorded = await Year.get(guild_id, current_year)
    return {
        'recorded_year': recorded.year if recorded and recorded.start_time == year_span.start_time else None,
        'current_year': current_year,
        'elapsed_days': elapsed_days,
        'era': 'AD' if guild_cfg.gregorian else 'PC',
        'epoch_time': year_span.start_time if guild_cfg.gregorian else guild_cfg.epoch.time,
        'epoch_year': current_year if guild_cfg.gregorian else guild_cfg.epoch.year,
        'year_span_start': year_span.start_time,
        'year_span_end': year_span.end_time,
        'year_span_duration': year_span.duration,
    }


@signed.get('/ops/info/epoch')
async def ops_info_epoch(guild_id: int) -> dict[str, Any]:
    guild_cfg = config.guild(guild_id)
    if guild_cfg.gregorian:
        raise HTTPException(status_code=409, detail='calendar is automatic')
    epoch = guild_cfg.epoch
    return {
        'time': epoch.time,
        'year': epoch.year,
        'length': epoch.length,
        'paused': epoch.paused,
        'rollover_minutes': epoch.rollover_minutes,
    }


@signed.get('/ops/info/scheduler')
async def ops_info_scheduler() -> dict[str, Any]:
    from nova_core.tasks import scheduler

    return {'running': list(scheduler.running_tasks), 'count': scheduler.count}


# --- ops: inspect ---


@signed.get('/ops/inspect/message')
async def ops_inspect_message(guild_id: int, channel_id: int, message_id: int) -> dict[str, Any]:
    from discord.utils import snowflake_time

    from nova_core.client import intake

    if not intake.enabled(guild_id):
        raise HTTPException(status_code=403, detail='message intake disabled')

    channel = bot.get_channel(channel_id)
    if channel is None:
        try:
            channel = await bot.fetch_channel(channel_id)
        except Exception as err:
            raise HTTPException(status_code=404, detail='channel unavailable') from err

    if not intake.allows_channel(guild_id, channel):
        raise HTTPException(status_code=403, detail='channel unavailable for inspection')
    message = None
    try:
        async for msg in channel.history(around=snowflake_time(message_id), limit=15):
            if msg.id == message_id:
                message = msg
                break
    except Exception as err:
        raise HTTPException(status_code=404, detail='could not read message history') from err

    if message is None or not intake.allows_message(guild_id, message):
        raise HTTPException(status_code=404, detail='message unavailable for inspection')

    return {
        'id': str(message.id),
        'author': {'id': str(message.author.id), 'name': str(message.author)},
        'channel_id': str(channel_id),
        'guild_id': str(guild_id),
        'timestamp': message.created_at.isoformat(),
        'edited_at': message.edited_at.isoformat() if message.edited_at else None,
        'pinned': message.pinned,
        'content': message.content,
        'embeds': [e.to_dict() for e in message.embeds],
        'attachments': [{'id': str(a.id), 'filename': a.filename, 'url': a.url} for a in message.attachments],
        'reactions': [{'emoji': str(r.emoji), 'count': r.count} for r in message.reactions],
    }


# --- app builder + task launcher ---


def build_app() -> FastAPI:
    """assemble the fastapi app; exposed for tests + e2e signed-curl scripts."""
    app = FastAPI(title='nova bridge', docs_url=None, redoc_url=None, openapi_url=None)
    app.include_router(unsigned)
    app.include_router(signed)
    return app


def start_bridge_task() -> None:
    """schedule the bridge uvicorn server on the bot's event loop after on_ready.

    using bot.loop avoids a second event loop and lets bridge handlers await
    pycord coroutines (fetch_guild, fetch_user) directly.
    """
    import uvicorn  # lazy: uvicorn is not present in unit/component test containers

    if getattr(bot, '_bridge_started', False):
        return

    app = build_app()
    server_config = uvicorn.Config(
        app,
        host='0.0.0.0',  # noqa: S104 - exposure is controlled by compose (no published port), not the bind address
        port=config.bridge.bot_port,
        log_config=None,
        access_log=False,
        lifespan='off',
    )
    server = uvicorn.Server(server_config)

    async def _serve() -> None:
        logger.info(f'starting bridge on 0.0.0.0:{config.bridge.bot_port}')
        try:
            await server.serve()
            bot._bridge_started = True
        except asyncio.CancelledError:
            logger.info('bridge cancelled; shutting down')
            raise
        except Exception:
            logger.exception('bridge server crashed')
            bot._bridge_started = False

    bot.loop.create_task(_serve())
