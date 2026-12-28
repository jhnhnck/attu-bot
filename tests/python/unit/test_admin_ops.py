# SPDX-License-Identifier: Apache-2.0
"""tests.python.unit.test_admin_ops | bridge ops forwarding endpoints."""

import os
import time as _time


os.environ['TZ'] = 'UTC'
_time.tzset()

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


pytestmark = pytest.mark.unit

auth = {'Authorization': 'Bearer valid-key'}


# --- fixtures ---


@pytest.fixture
def mock_bridge():
    bridge = MagicMock()
    bridge.get_guild_info = AsyncMock(return_value={'id': '111', 'name': 'Test Guild', 'icon_url': None})
    bridge.get_guild_channels = AsyncMock(return_value=[])
    bridge.get_guild_roles = AsyncMock(return_value=[])
    bridge.get_op = AsyncMock(return_value={'ok': True})
    bridge.post_op = AsyncMock(return_value={'ok': True})
    return bridge


@pytest.fixture
def client(mock_bridge):
    from attu_server.api.admin import router as admin_router
    from attu_server.config import AuthConfig, BridgeConfig, DatabaseConfig, GuildEntry, ServerConfig

    cfg = ServerConfig(
        database=DatabaseConfig(url='mongodb://localhost:27017', name='test'),
        bridge=BridgeConfig(secret='test-bridge-secret'),
        auth=AuthConfig(api_keys=['valid-key']),
        guilds=[GuildEntry(id=111, role='primary')],
    )

    mock_storage = MagicMock()
    mock_storage.get_db = MagicMock(return_value=MagicMock())

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.config = cfg
        app.state.bridge = mock_bridge
        app.state.storage = mock_storage
        yield

    app = FastAPI(lifespan=lifespan)
    app.include_router(admin_router, prefix='/api')

    with TestClient(app) as tc:
        yield tc


# --- global ops (no guild required) ---


def test_info_version_forwards_to_bridge(client, mock_bridge):
    r = client.get('/api/admin/ops/info/version', headers=auth)
    assert r.status_code == 200
    mock_bridge.get_op.assert_awaited_once_with('/bridge/ops/info/version')


def test_info_scheduler_forwards_to_bridge(client, mock_bridge):
    r = client.get('/api/admin/ops/info/scheduler', headers=auth)
    assert r.status_code == 200
    mock_bridge.get_op.assert_awaited_once_with('/bridge/ops/info/scheduler')


def test_trigger_logo_forwards_to_bridge(client, mock_bridge):
    r = client.post('/api/admin/ops/trigger/logo', headers=auth)
    assert r.status_code == 200
    mock_bridge.post_op.assert_awaited_once_with('/bridge/ops/trigger/logo')


def test_trigger_emoji_sync_forwards_to_bridge(client, mock_bridge):
    r = client.post('/api/admin/ops/trigger/emoji-sync', headers=auth)
    assert r.status_code == 200
    mock_bridge.post_op.assert_awaited_once_with('/bridge/ops/trigger/emoji-sync')


def test_inspect_message_forwards_params(client, mock_bridge):
    r = client.get('/api/admin/ops/inspect/message?guild_id=111&channel_id=222&message_id=333', headers=auth)
    assert r.status_code == 200
    mock_bridge.get_op.assert_awaited_once_with(
        '/bridge/ops/inspect/message',
        params={'guild_id': 111, 'channel_id': 222, 'message_id': 333},
    )


def test_global_ops_require_auth(client):
    r = client.get('/api/admin/ops/info/version')
    assert r.status_code == 401


# --- guild-scoped ops ---


def test_backfill_channel_forwards_to_bridge(client, mock_bridge):
    r = client.post('/api/admin/ops/test-guild/backfill/channel', json={'channel_id': 111001}, headers=auth)
    assert r.status_code == 200
    mock_bridge.post_op.assert_awaited_once_with(
        '/bridge/ops/backfill/channel',
        {'guild_id': 111, 'channel_id': 111001},
    )


def test_backfill_guild_forwards_to_bridge(client, mock_bridge):
    r = client.post('/api/admin/ops/test-guild/backfill/guild', json={'lookback_days': 3}, headers=auth)
    assert r.status_code == 200
    mock_bridge.post_op.assert_awaited_once_with(
        '/bridge/ops/backfill/guild',
        {'guild_id': 111, 'lookback_days': 3},
    )


def test_ccboard_regen_forwards_to_bridge(client, mock_bridge):
    r = client.post('/api/admin/ops/test-guild/ccboard/regen', headers=auth)
    assert r.status_code == 200
    mock_bridge.post_op.assert_awaited_once_with('/bridge/ops/ccboard/regen', {'guild_id': '111'})


def test_ccboard_purge_forwards_to_bridge(client, mock_bridge):
    r = client.post('/api/admin/ops/test-guild/ccboard/purge', json={'message_id': 9999}, headers=auth)
    assert r.status_code == 200
    mock_bridge.post_op.assert_awaited_once_with(
        '/bridge/ops/ccboard/purge',
        {'guild_id': 111, 'message_id': 9999},
    )


def test_ccboard_reactions_forwards_params(client, mock_bridge):
    r = client.get('/api/admin/ops/test-guild/ccboard/reactions?message_id=9999', headers=auth)
    assert r.status_code == 200
    mock_bridge.get_op.assert_awaited_once_with(
        '/bridge/ops/ccboard/reactions',
        params={'guild_id': 111, 'message_id': 9999},
    )


def test_guild_op_404_unknown_slug(client, mock_bridge):
    r = client.post('/api/admin/ops/no-such-guild/ccboard/regen', headers=auth)
    assert r.status_code == 404
    mock_bridge.post_op.assert_not_awaited()


def test_trigger_year_links_forwards_to_bridge(client, mock_bridge):
    r = client.post('/api/admin/ops/test-guild/trigger/year-links', headers=auth)
    assert r.status_code == 200
    mock_bridge.post_op.assert_awaited_once_with('/bridge/ops/trigger/year-links', {'guild_id': 111})


def test_info_epoch_forwards_to_bridge(client, mock_bridge):
    r = client.get('/api/admin/ops/test-guild/info/epoch', headers=auth)
    assert r.status_code == 200
    mock_bridge.get_op.assert_awaited_once_with('/bridge/ops/info/epoch', params={'guild_id': 111})


@pytest.mark.parametrize(('body', 'dry_run'), [({}, True), ({'dry_run': False}, False)])
def test_recover_forwards_string_guild_id(client, mock_bridge, body, dry_run):
    response = client.post('/api/admin/ops/test-guild/ccboard/recover', json=body, headers=auth)
    assert response.status_code == 200
    mock_bridge.post_op.assert_awaited_once_with('/bridge/ops/ccboard/recover', {'guild_id': '111', 'resume': False, 'dry_run': dry_run}, timeout=3600.0)


def test_recover_rejects_invalid_or_blocked_requests(client, mock_bridge):
    path = '/api/admin/ops/test-guild/ccboard/recover'
    assert client.post(path, json={'dry_run': 'false'}, headers=auth).status_code == 422
    assert client.post(path, json={}).status_code in (401, 403)
    mock_bridge.post_op.assert_not_awaited()
    mock_bridge.post_op.return_value = {'blocked': 'enable ccboard first'}
    response = client.post(path, json={'dry_run': False}, headers=auth)
    assert response.status_code == 409
    assert 'enable ccboard' in response.json()['detail']


@pytest.mark.parametrize('operation', ['recover', 'recount'])
def test_ccboard_recovery_forwards_string_ids(client, mock_bridge, operation):
    body = {'dry_run': True}
    if operation == 'recount':
        body['message_id'] = '123456789123456789'
    response = client.post(f'/api/admin/ops/test-guild/ccboard/{operation}', json=body, headers=auth)
    assert response.status_code == 200
    if operation == 'recover':
        body['resume'] = False
    mock_bridge.post_op.assert_awaited_once_with(f'/bridge/ops/ccboard/{operation}', {'guild_id': '111', **body}, timeout=120.0 if operation == 'recount' else 3600.0)


@pytest.mark.parametrize('operation', ['regen-linked', 'recover', 'status'])
def test_board_maintenance_forwarding(client, mock_bridge, operation):
    path = f'/api/admin/ops/test-guild/ccboard/{operation}'
    body = {'resume': operation != 'status'}
    if operation == 'recover':
        assert client.post(path, json={'dry_run': 'false'}, headers=auth).status_code == 422
        body['dry_run'] = False
    if operation != 'status':
        assert client.post(path, json={'resume': 'true'}, headers=auth).status_code == 422
    assert client.post(path, json=body).status_code in (401, 403)
    assert client.post(path, json=body, headers=auth).status_code == 200
    mock_bridge.post_op.assert_awaited_once_with(f'/bridge/ops/ccboard/{operation}', {'guild_id': '111', **body}, timeout=3600.0)


def test_permission_audit_scope_and_validation(client, mock_bridge):
    path = '/api/admin/ops/test-guild/permissions'
    assert client.post(path, json={}).status_code in (401, 403)
    for preview in ({'guild_id': 111}, {'guild_id': '111', 'logs': 123}, {'guild_id': '111', 'unknown': 'sensitive'}):
        response = client.post(path, json={'preview': preview}, headers=auth)
        assert response.status_code == 422
        assert 'sensitive' not in response.text
    assert client.post(path, json={'preview': {'guild_id': '112'}}, headers=auth).status_code == 400
    mock_bridge.post_op.assert_not_awaited()
    for body in ({}, {'preview': {'guild_id': '111', 'logs': '333'}}):
        assert client.post(path, json=body, headers=auth).json() == {'ok': True}
        mock_bridge.post_op.assert_awaited_with('/bridge/ops/permissions', {'guild_id': '111', **body})
    mock_bridge.trigger_reload.assert_not_called()
    mock_bridge.invalidate_guild_cache.assert_not_called()


@pytest.mark.parametrize(('upstream', 'status'), [(503, 503), (500, 502)])
def test_permission_audit_readiness_error(client, mock_bridge, upstream, status):
    request = httpx.Request('POST', 'http://core/bridge/ops/permissions')
    mock_bridge.post_op.side_effect = httpx.HTTPStatusError('private', request=request, response=httpx.Response(upstream, text='private'))
    response = client.post('/api/admin/ops/test-guild/permissions', json={}, headers=auth)
    assert response.status_code == status
    assert 'private' not in response.text


def test_ccboard_duplicate_audit(client, mock_bridge):
    path = '/api/admin/ops/test-guild/ccboard/duplicates'
    assert client.get(path).status_code in (401, 403)
    mock_bridge.get_op.return_value = {'duplicates': []}
    assert client.get(path, headers=auth).json() == {'duplicates': []}
    mock_bridge.get_op.assert_awaited_once_with('/bridge/ops/ccboard/duplicates', params={'guild_id': '111'}, timeout=120.0)
    mock_bridge.post_op.assert_not_awaited()


def test_duplicate_removal_requires_explicit_review(client, mock_bridge):
    path = '/api/admin/ops/test-guild/ccboard/duplicates'
    body = {'confirm': True, 'revision': 'a' * 64}
    assert client.post(path, json=body).status_code in (401, 403)
    for invalid in ({}, {'confirm': True}, {**body, 'confirm': 'true'}, {**body, 'guild_id': '222'}, {**body, 'revision': 'invalid'}):
        assert client.post(path, json=invalid, headers=auth).status_code == 422
    assert client.post(path, json={**body, 'confirm': False}, headers=auth).status_code == 409
    mock_bridge.post_op.assert_not_awaited()
    mock_bridge.post_op.return_value = {'blocked': 'duplicate report changed'}
    assert client.post(path, json=body, headers=auth).status_code == 409
    mock_bridge.post_op.assert_awaited_once_with('/bridge/ops/ccboard/duplicates', {'guild_id': '111', **body}, timeout=3600.0)
    mock_bridge.post_op.return_value = {'deleted': 18}
    assert client.post(path, json=body, headers=auth).json() == {'deleted': 18}


def test_retention_inventory_is_read_only(client, mock_bridge):
    path = '/api/admin/ops/test-guild/retention'
    assert client.post(path).status_code == 401
    assert client.post(path, headers=auth).status_code == 200
    mock_bridge.post_op.assert_awaited_once_with('/bridge/ops/retention', {'guild_id': '111'})
    mock_bridge.trigger_reload.assert_not_called()


def test_ccboard_backlog_is_read_only_and_guild_scoped(client, mock_bridge):
    path = '/api/admin/ops/test-guild/ccboard/backlog'
    assert client.get(path).status_code == 401
    assert client.get(path.replace('test-guild', 'unknown'), headers=auth).status_code == 404
    assert client.get(path, headers=auth).json() == {'ok': True}
    mock_bridge.get_op.assert_awaited_once_with('/bridge/ops/ccboard/backlog', params={'guild_id': '111'}, timeout=90.0)
    mock_bridge.post_op.assert_not_awaited()


def test_conversion_route_removed(client, mock_bridge):
    assert client.post('/api/admin/ops/test-guild/ccboard/convert', json={}, headers=auth).status_code == 404
    mock_bridge.post_op.assert_not_awaited()
