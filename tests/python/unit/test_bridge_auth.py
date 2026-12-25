# SPDX-License-Identifier: Apache-2.0
"""tests.python.unit.test_bridge_auth | bridge router rejects unsigned/stale/forged requests."""

import os
import time as _time


os.environ['TZ'] = 'UTC'
_time.tzset()

import time
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient


pytestmark = pytest.mark.unit


@pytest.fixture
def bridge_config():
    """install a minimal BridgeConfig on the nova_core config singleton for the test."""
    from nova_core.client.core import config
    from nova_core.config import BridgeConfig

    config.bridge = BridgeConfig(secret='unit-test-secret', bot_port=5050, replay_window=60)
    yield config.bridge
    config.bridge = None


@pytest.fixture
def client(bridge_config):
    """build the bridge fastapi app with discord lookups patched out."""
    from nova_core.bridge.router import build_app

    # discord_integration calls would touch pycord; not exercised here
    with patch('nova_core.bridge.router.di'):
        app = build_app()
        with TestClient(app) as tc:
            yield tc


def _sign(secret: str, method: str, path: str, body: bytes, ts: int) -> str:
    import hashlib
    import hmac

    payload = f'{ts}\n{method.upper()}\n{path}\n'.encode() + body
    digest = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
    return f't={ts},v1={digest}'


# --- /bridge/health is unsigned ---


def test_health_unsigned_ok(client):
    r = client.get('/bridge/health')
    assert r.status_code == 200
    body = r.json()
    assert body['status'] == 'ok'
    assert 'schema' in body
    assert 'config_version' in body


# --- signed endpoints reject unauthenticated requests ---


def test_invalidate_cache_missing_signature(client):
    r = client.post('/bridge/cache/invalidate', json={'guild_id': 1})
    assert r.status_code == 401
    assert 'missing' in r.json()['detail']


def test_invalidate_cache_malformed_signature(client):
    r = client.post('/bridge/cache/invalidate', json={'guild_id': 1}, headers={'x-bridge-signature': 'garbage'})
    assert r.status_code == 401
    assert 'malformed' in r.json()['detail']


def test_invalidate_cache_stale_timestamp(client, bridge_config):
    body = b'{"guild_id":1}'
    stale_ts = int(time.time()) - bridge_config.replay_window - 5
    sig = _sign(bridge_config.secret, 'POST', '/bridge/cache/invalidate', body, stale_ts)

    r = client.post('/bridge/cache/invalidate', content=body, headers={'x-bridge-signature': sig, 'content-type': 'application/json'})
    assert r.status_code == 401
    assert 'stale' in r.json()['detail']


def test_invalidate_cache_wrong_secret(client, bridge_config):
    body = b'{"guild_id":1}'
    ts = int(time.time())
    sig = _sign('wrong-secret', 'POST', '/bridge/cache/invalidate', body, ts)

    r = client.post('/bridge/cache/invalidate', content=body, headers={'x-bridge-signature': sig, 'content-type': 'application/json'})
    assert r.status_code == 401
    assert 'invalid' in r.json()['detail']


def test_invalidate_cache_tampered_body(client, bridge_config):
    """signed for one body, posted with another -> rejected"""
    signed_body = b'{"guild_id":1}'
    actual_body = b'{"guild_id":2}'
    ts = int(time.time())
    sig = _sign(bridge_config.secret, 'POST', '/bridge/cache/invalidate', signed_body, ts)

    r = client.post('/bridge/cache/invalidate', content=actual_body, headers={'x-bridge-signature': sig, 'content-type': 'application/json'})
    assert r.status_code == 401


def test_invalidate_cache_valid_signature(client, bridge_config):
    body = b'{"guild_id":1}'
    ts = int(time.time())
    sig = _sign(bridge_config.secret, 'POST', '/bridge/cache/invalidate', body, ts)

    r = client.post('/bridge/cache/invalidate', content=body, headers={'x-bridge-signature': sig, 'content-type': 'application/json'})
    assert r.status_code == 200
    assert r.json() == {'success': True}


@pytest.mark.parametrize('operation', ['convert', 'regen', 'regen-linked', 'status', 'recover', 'recount'])
def test_ccboard_routes_require_signature(client, operation):
    assert client.post(f'/bridge/ops/ccboard/{operation}', json={'guild_id': '111'}).status_code == 401


def test_signed_conversion_preview_and_paused_guard(client, bridge_config, make_guild, monkeypatch):
    from nova_core.ccboard import migration
    from nova_core.client.core import config

    monkeypatch.setattr(config, 'guild_entries', [])
    cfg = make_guild(guild_id=111)
    cfg.ccboard.emojis = {'⭐': 1}
    path = '/bridge/ops/ccboard/convert'

    def send(body):
        signature = _sign(bridge_config.secret, 'POST', path, body, int(time.time()))
        return client.post(path, content=body, headers={'x-bridge-signature': signature, 'content-type': 'application/json'})

    with patch.object(migration, 'job_convert_starboard_to_ccboard', return_value={'entries_processed': 2}) as job:
        assert send(b'{"guild_id":"111"}').json() == {'dry_run': True, 'stats': {'entries_processed': 2}}
        job.assert_awaited_once_with(111, dry_run=True, paused_config=None)
        assert 'disable both' in send(b'{"guild_id":"111","dry_run":false}').json()['blocked']
        assert send(b'{"guild_id":"111","dry_run":"false"}').status_code == 422
        assert send(b'{"guild_id":"112"}').status_code == 404
        job.assert_awaited_once()


async def test_conversion_rejects_overlapping_previews(make_guild):
    from nova_core.ccboard import migration

    cfg = make_guild()
    cfg.ccboard.emojis = {'⭐': 1}

    async def nested_preview(*args, **kwargs):
        with pytest.raises(migration.ConversionBlockedError, match='already running'):
            await migration.convert_guild(cfg.id)
        raise TimeoutError

    with patch.object(migration, 'job_convert_starboard_to_ccboard', side_effect=nested_preview), pytest.raises(TimeoutError):
        await migration.convert_guild(cfg.id)
    assert cfg.id not in migration._converting


async def test_conversion_requires_paused_boards_and_matching_settings(make_guild):
    from nova_core.ccboard.migration import ConversionBlockedError, convert_guild

    cfg = make_guild()
    with pytest.raises(ConversionBlockedError, match='weights'):
        await convert_guild(cfg.id)
    cfg.ccboard.emojis = {'⭐': 1}
    cfg.starboard.enabled = False
    cfg.ccboard.enabled = True
    with pytest.raises(ConversionBlockedError, match='disable both'):
        await convert_guild(cfg.id, dry_run=False)
    cfg.ccboard.enabled = False
    cfg.starboard.channel_id = 456
    with pytest.raises(ConversionBlockedError, match='existing starboard channel'):
        await convert_guild(cfg.id, dry_run=False)
    cfg.ccboard.channel_id = 456
    cfg.starboard.emojis = {'🔥': '#ffeedd'}
    with pytest.raises(ConversionBlockedError, match='legacy emoji'):
        await convert_guild(cfg.id, dry_run=False)


@pytest.mark.parametrize('operation', ['convert', 'regen-linked', 'recover', 'status'])
def test_signed_maintenance(client, bridge_config, operation):
    from nova_core.ccboard import maintenance

    path = f'/bridge/ops/ccboard/{operation}'
    body = b'{"guild_id":"111","resume":true,"dry_run":false}'
    signature = _sign(bridge_config.secret, 'POST', path, body, int(time.time()))
    with patch.object(maintenance, 'start', return_value={'state': 'running'}) as start, patch.object(maintenance, 'status', return_value={'state': 'idle'}) as status:
        response = client.post(path, content=body, headers={'x-bridge-signature': signature, 'content-type': 'application/json'})
        assert response.status_code == 200
        if operation == 'status':
            status.assert_awaited_once_with(111)
            start.assert_not_awaited()
        elif operation == 'recover':
            start.assert_awaited_once_with(111, 'recover', resume=True, dry_run=False)
        else:
            start.assert_awaited_once_with(111, 'convert' if operation == 'convert' else 'linked', resume=True)


def test_signed_recovery_defaults_to_preview(client, bridge_config):
    from nova_core.ccboard import maintenance

    path = '/bridge/ops/ccboard/recover'
    body = b'{"guild_id":"111"}'
    signature = _sign(bridge_config.secret, 'POST', path, body, int(time.time()))
    with patch.object(maintenance, 'start', return_value={'state': 'running'}) as start:
        response = client.post(path, content=body, headers={'x-bridge-signature': signature, 'content-type': 'application/json'})
        assert response.json() == {'state': 'running'}
        start.assert_awaited_once_with(111, 'recover', resume=False, dry_run=True)


def test_stale_checkpoint_and_private_status():
    from freezegun import freeze_time

    from nova_core.ccboard.maintenance import Progress

    with freeze_time('2026-12-23') as clock:
        progress = Progress(operation='linked', fingerprint='internal', total=3, stats={}, updated_at=int(time.time()))
        assert progress.report()['state'] == 'running'
        assert not {'revision', 'fingerprint', 'pending'} & progress.report().keys()
        clock.tick(120)
        assert progress.report()['state'] == 'interrupted'
        progress.state = 'complete'
        assert progress.report()['state'] == 'complete'


@pytest.mark.parametrize(
    ('method', 'operation'),
    [
        ('GET', 'info/epoch'),
        ('GET', 'info/year-stats'),
        ('GET', 'info/version'),
        ('GET', 'info/scheduler'),
        ('GET', 'inspect/message'),
        ('GET', 'ccboard/reactions'),
        ('GET', 'ccboard/duplicates'),
        ('POST', 'ccboard/cleanup'),
        ('POST', 'ccboard/purge'),
        ('POST', 'backfill/channel'),
        ('POST', 'backfill/guild'),
        ('POST', 'trigger/logo'),
        ('POST', 'trigger/year-links'),
        ('POST', 'trigger/emoji-sync'),
    ],
)
def test_admin_ops_use_one_bridge_prefix_and_require_auth(client, method, operation):
    """admin route mocks bypass the actual bridge mount and signature dependency."""
    assert client.request(method, f'/bridge/ops/{operation}').status_code == 401
    assert client.request(method, f'/bridge/bridge/ops/{operation}').status_code == 404


def test_signed_calendar_requests(client, bridge_config, make_guild, monkeypatch):
    from nova_core.client import calendar
    from nova_core.client.core import config

    monkeypatch.setattr(config, 'guild_entries', [])
    guild = make_guild(guild_id=111)
    guild.epoch.year = 85
    guild.epoch.time = 1700000000
    span = calendar.AttuYearSpan(start_time=1, end_time=2, duration=14)

    def read(name):
        path = f'/bridge/ops/info/{name}'
        signature = _sign(bridge_config.secret, 'GET', path, b'', int(time.time()))
        response = client.get(path, params={'guild_id': '111'}, headers={'x-bridge-signature': signature})
        assert response.status_code == 200
        return response.json()

    assert read('epoch') == guild.epoch.model_dump()
    with patch.object(calendar, 'get_year_status', return_value=(14, 86)), patch.object(calendar, 'get_year_span', return_value=span):
        stats = read('year-stats')
    assert stats['current_year'] == 86
    assert stats['epoch_year'] == 85
    assert stats['epoch_time'] == 1700000000


async def test_admin_client_signed_json_reaches_bot(bridge_config):
    """exercise actual HTTP encoding and body validation omitted by mocked admin forwarding and manual bridge headers."""
    import httpx
    from attu_server.bridge_client import BridgeClient
    from attu_server.config import BridgeConfig

    from nova_core.bridge.router import build_app
    from nova_core.ccboard import maintenance, migration
    from nova_core.client.core import config

    settings = BridgeConfig(secret=bridge_config.secret)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=build_app()), base_url=settings.bot_url) as client:
        with patch('attu_server.bridge_client.httpx.AsyncClient', return_value=client):
            bridge = BridgeClient(settings)
        payload = {'guild_id': '111', 'resume': False}
        with patch.object(maintenance, 'status', return_value={'state': 'idle'}) as status:
            assert await bridge.post_op('/bridge/ops/ccboard/status', payload, timeout=3600.0) == {'state': 'idle'}
            status.assert_awaited_once_with(111)
        with patch.object(migration, 'convert_guild', return_value={'entries_processed': 1}) as preview:
            result = await bridge.post_op('/bridge/ops/ccboard/convert', {**payload, 'dry_run': True})
            assert result['dry_run'] is True
            preview.assert_awaited_once_with(111)
        with patch('nova_core.bridge.router.di.invalidate_guild_cache') as invalidate, patch.object(config, 'load_guild', return_value=True) as reload_guild:
            await bridge.invalidate_guild_cache(111)
            await bridge.trigger_reload('guild', 111)
            invalidate.assert_called_once_with(111)
            reload_guild.assert_awaited_once_with(111)


def test_signed_permission_audit(client, bridge_config, make_guild, monkeypatch):
    import json
    from unittest.mock import AsyncMock, MagicMock

    from nova_core.client.core import bot

    path = '/bridge/ops/permissions'

    def send(**data):
        body = json.dumps(data).encode()
        signature = _sign(bridge_config.secret, 'POST', path, body, int(time.time()))
        return client.post(path, content=body, headers={'x-bridge-signature': signature, 'content-type': 'application/json'})

    cfg = make_guild(guild_id=111)
    cfg.ccboard.enabled = True
    cfg.ccboard.channel_id = 0
    guild = MagicMock(id=111, unavailable=False, channels=[MagicMock(id=333)], active_threads=AsyncMock(return_value=[]))
    guild.fetch_channels = AsyncMock(return_value=guild.channels)
    monkeypatch.setattr(bot, 'get_guild', lambda _: guild)
    monkeypatch.setattr(bot, 'is_ready', lambda: True)
    monkeypatch.setattr(bot, '_bot_initialized', False)
    assert client.post(path, json={'guild_id': '111'}).status_code == 401
    assert send(guild_id='999').status_code == 404
    assert send(guild_id='111', preview={'guild_id': '999'}).status_code == 400
    assert send(guild_id='111').status_code == 503
    guild.active_threads.assert_not_called()
    monkeypatch.setattr(bot, '_bot_initialized', True)
    report = send(guild_id='111', preview={'guild_id': '111', 'welcome': '444'}).json()
    assert report['preview']
    assert not report['ok']
    assert report['checks'][0]['target_id'] == '444'
    current = send(guild_id='111').json()
    assert not current['preview']
    assert not current['ok']
    assert current['checks'][0]['feature'] == 'ccboard'
    assert cfg.ccboard.channel_id == 0


def test_signed_duplicate_audit(client, bridge_config, make_guild, monkeypatch):
    from unittest.mock import MagicMock

    from nova_core import ccboard
    from nova_core.bridge import router
    from nova_core.ccboard import auditor

    cfg = make_guild(guild_id=111)
    monkeypatch.setattr(router.config, 'authorized_guilds', {111})
    monkeypatch.setattr(router.config, 'valid_guilds', [111])
    monkeypatch.setattr(router, 'bot', MagicMock())
    router.bot.user.id = 123
    monkeypatch.setattr(ccboard, '_entry_repo', MagicMock())
    monkeypatch.setattr(ccboard, '_reaction_repo', MagicMock())
    path = '/bridge/ops/ccboard/duplicates'
    signature = _sign(bridge_config.secret, 'GET', path, b'', int(time.time()))
    with patch.object(auditor, 'duplicate_report', return_value={'duplicates': []}) as audit:
        headers = {'x-bridge-signature': signature}
        assert client.get(path, params={'guild_id': '112'}, headers=headers).status_code == 404
        audit.assert_not_awaited()
        assert client.get(path, params={'guild_id': '111'}, headers=headers).json() == {'duplicates': []}
        audit.assert_awaited_once_with(cfg, 123)


def test_signed_duplicate_removal(client, bridge_config, make_guild, monkeypatch):
    import json
    from unittest.mock import MagicMock

    from nova_core import ccboard
    from nova_core.bridge import router
    from nova_core.ccboard import duplicates

    guild = make_guild(guild_id=111)
    monkeypatch.setattr(router, 'bot', MagicMock())
    monkeypatch.setattr(ccboard, '_entry_repo', MagicMock())
    monkeypatch.setattr(ccboard, '_reaction_repo', MagicMock())
    path = '/bridge/ops/ccboard/duplicates'

    def send(guild_id, confirm):
        body = json.dumps({'guild_id': guild_id, 'revision': 'a' * 64, 'confirm': confirm}).encode()
        signature = _sign(bridge_config.secret, 'POST', path, body, int(time.time()))
        return client.post(path, content=body, headers={'x-bridge-signature': signature, 'content-type': 'application/json'})

    with patch.object(duplicates, 'remove_duplicates', return_value={'deleted': 1}) as remove:
        assert client.post(path, json={}).status_code == 401
        assert send('222', True).status_code == 404
        assert send('111', 'true').status_code == 422
        assert 'blocked' in send('111', False).json()
        remove.assert_not_awaited()
        assert send('111', True).json() == {'deleted': 1}
        remove.assert_awaited_once_with(guild, 'a' * 64)


def test_signed_board_backlog(client, bridge_config, make_guild, monkeypatch):
    from unittest.mock import MagicMock

    from nova_core import ccboard
    from nova_core.bridge import router
    from nova_core.ccboard import manager

    make_guild(guild_id=111)
    monkeypatch.setattr(router.config, 'authorized_guilds', {111})
    monkeypatch.setattr(router.config, 'valid_guilds', [111])
    monkeypatch.setattr(router, 'bot', MagicMock())
    monkeypatch.setattr(ccboard, '_entry_repo', MagicMock())
    monkeypatch.setattr(ccboard, '_reaction_repo', MagicMock())
    path = '/bridge/ops/ccboard/backlog'
    headers = {'x-bridge-signature': _sign(bridge_config.secret, 'GET', path, b'', int(time.time()))}
    with patch.object(manager, 'backlog', return_value={'dirty': 7, 'enabled': True}) as report:
        assert client.get(path, params={'guild_id': '111'}).status_code == 401
        assert client.get(path, params={'guild_id': '112'}, headers=headers).status_code == 404
        report.assert_not_awaited()
        assert client.get(path, params={'guild_id': '111'}, headers=headers).json() == {'dirty': 7, 'enabled': True}
        report.assert_awaited_once_with(111)
