# SPDX-License-Identifier: Apache-2.0
"""tests.python.unit.test_admin_config | guild config get/patch endpoints."""

import os
import time as _time


os.environ['TZ'] = 'UTC'
_time.tzset()

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


pytestmark = pytest.mark.unit

auth = {'Authorization': 'Bearer valid-key'}


# --- fixtures ---


@pytest.fixture
def mock_bridge():
    """bridge returning a single guild with two channels and one role."""
    channels = [
        {'id': '111001', 'name': 'general', 'type': 'text_channel', 'position': 0, 'category_id': None, 'is_thread': False},
        {'id': '111002', 'name': 'announcements', 'type': 'text_channel', 'position': 1, 'category_id': None, 'is_thread': False},
    ]
    roles = [
        {'id': '111010', 'name': 'Admin', 'color': '0x0', 'position': 2, 'managed': False, 'is_default': False},
    ]
    bridge = MagicMock()
    bridge.get_guild_info = AsyncMock(return_value={'id': '111', 'name': 'Test Guild', 'icon_url': None})
    bridge.get_guild_channels = AsyncMock(return_value=channels)
    bridge.get_guild_roles = AsyncMock(return_value=roles)
    bridge.invalidate_guild_cache = AsyncMock()
    bridge.trigger_reload = AsyncMock()
    return bridge


@pytest.fixture
def sample_doc():
    """real GuildConfigDocument with known field values for assertion."""
    from attu_models.documents import GuildConfigDocument

    return GuildConfigDocument(
        guild_id=111,
        channels={'log_channel': 111001, 'announcement_channel': 111002},
        epoch={'year': 100, 'rollover_minutes': 1020},
        roles={'announcements_role': 111010},
        users={},
        starboard={'channel': 111001, 'log_channel': 111001, 'threshold': 3},
        ccboard={'channel': 111002, 'threshold': 5},
    )


@pytest.fixture
def client(mock_bridge, sample_doc):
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


def _make_repo_mock(doc, update_field=None):
    """build a ConfigRepository mock with get_guild returning doc and optional update_guild_field side-effect."""
    mock_repo = AsyncMock()
    mock_repo.get_guild = AsyncMock(return_value=doc)
    mock_repo.update_guild_field = update_field if update_field is not None else AsyncMock()
    return mock_repo


# --- GET /admin/guilds/{slug}/config/{key} ---


def test_get_config_roundtrip(client, sample_doc):
    """GET returns the stored value for a real GuildConfigDocument field."""
    mock_repo = _make_repo_mock(sample_doc)
    with patch('attu_server.api.admin.config_routes.ConfigRepository', return_value=mock_repo):
        r = client.get('/api/admin/guilds/test-guild/config/starboard.channel', headers=auth)
    assert r.status_code == 200
    data = r.json()
    assert data['key'] == 'starboard.channel'
    assert data['value'] == 111001


def test_get_config_top_level_field(client, sample_doc):
    """GET on a top-level model field (guild_id) returns its value."""
    mock_repo = _make_repo_mock(sample_doc)
    with patch('attu_server.api.admin.config_routes.ConfigRepository', return_value=mock_repo):
        r = client.get('/api/admin/guilds/test-guild/config/guild_id', headers=auth)
    assert r.status_code == 200
    assert r.json()['value'] == 111


def test_get_config_422_unknown_top_level(client, sample_doc):
    """GET with a key segment not in GuildConfigDocument.model_fields returns 422."""
    mock_repo = _make_repo_mock(sample_doc)
    with patch('attu_server.api.admin.config_routes.ConfigRepository', return_value=mock_repo):
        r = client.get('/api/admin/guilds/test-guild/config/nonexistent_section.foo', headers=auth)
    assert r.status_code == 422


def test_get_config_404_unknown_guild(client, sample_doc):
    """GET with an unrecognized guild slug returns 404."""
    mock_repo = _make_repo_mock(sample_doc)
    with patch('attu_server.api.admin.config_routes.ConfigRepository', return_value=mock_repo):
        r = client.get('/api/admin/guilds/no-such-guild/config/starboard.channel', headers=auth)
    assert r.status_code == 404


# --- PATCH /admin/guilds/{slug}/config/{key} ---


def test_patch_config_roundtrip(client, sample_doc, mock_bridge):
    """PATCH sets a field and returns the new value; update_guild_field is called with the right args."""
    update_calls = []

    async def record_update(guild_id, key, value):
        update_calls.append((guild_id, key, value))

    mock_repo = _make_repo_mock(sample_doc, update_field=record_update)
    with patch('attu_server.api.admin.config_routes.ConfigRepository', return_value=mock_repo):
        r = client.patch(
            '/api/admin/guilds/test-guild/config/starboard.threshold',
            json={'value': 7},
            headers=auth,
        )
    assert r.status_code == 200
    data = r.json()
    assert data['key'] == 'starboard.threshold'
    assert data['value'] == 7
    assert update_calls == [(111, 'starboard.threshold', 7)]


def test_patch_config_slug_to_snowflake(client, sample_doc, mock_bridge):
    """PATCH a *_channel field with a channel slug; stored value is the integer snowflake."""
    update_calls = []

    async def record_update(guild_id, key, value):
        update_calls.append((guild_id, key, value))

    mock_repo = _make_repo_mock(sample_doc, update_field=record_update)
    with patch('attu_server.api.admin.config_routes.ConfigRepository', return_value=mock_repo):
        r = client.patch(
            '/api/admin/guilds/test-guild/config/starboard.log_channel',
            json={'value': 'general'},
            headers=auth,
        )
    assert r.status_code == 200
    data = r.json()
    # 'general' slug resolved to snowflake 111001
    assert data['value'] == 111001
    assert update_calls == [(111, 'starboard.log_channel', 111001)]


def test_patch_config_slug_to_snowflake_not_slug(client, sample_doc, mock_bridge):
    """PATCH a *_channel field with a raw integer string; stored as the integer."""
    update_calls = []

    async def record_update(guild_id, key, value):
        update_calls.append((guild_id, key, value))

    mock_repo = _make_repo_mock(sample_doc, update_field=record_update)
    with patch('attu_server.api.admin.config_routes.ConfigRepository', return_value=mock_repo):
        r = client.patch(
            '/api/admin/guilds/test-guild/config/starboard.log_channel',
            json={'value': '111001'},
            headers=auth,
        )
    assert r.status_code == 200
    assert r.json()['value'] == 111001


def test_patch_config_422_invalid_key_path(client, sample_doc):
    """PATCH with a top-level key not in model_fields returns 422."""
    mock_repo = _make_repo_mock(sample_doc)
    with patch('attu_server.api.admin.config_routes.ConfigRepository', return_value=mock_repo):
        r = client.patch(
            '/api/admin/guilds/test-guild/config/bad_section.field',
            json={'value': 42},
            headers=auth,
        )
    assert r.status_code == 422


def test_patch_config_422_type_mismatch(client, sample_doc, mock_bridge):
    """PATCH a *_channel field with a value that is neither a slug nor parseable as int returns 422.

    no bool field exists in GuildConfigDocument, so this tests the _channel coercion path as
    the equivalent type-mismatch case.
    """
    mock_repo = _make_repo_mock(sample_doc)
    with patch('attu_server.api.admin.config_routes.ConfigRepository', return_value=mock_repo):
        r = client.patch(
            '/api/admin/guilds/test-guild/config/starboard.log_channel',
            json={'value': 'not-a-number-or-slug'},
            headers=auth,
        )
    assert r.status_code == 422


def test_patch_config_404_unknown_guild(client, sample_doc):
    """PATCH with an unrecognized guild slug returns 404."""
    mock_repo = _make_repo_mock(sample_doc)
    with patch('attu_server.api.admin.config_routes.ConfigRepository', return_value=mock_repo):
        r = client.patch(
            '/api/admin/guilds/no-such-guild/config/starboard.threshold',
            json={'value': 10},
            headers=auth,
        )
    assert r.status_code == 404


def test_patch_config_calls_bridge_invalidate_and_reload(client, sample_doc, mock_bridge):
    """every successful PATCH calls bridge.invalidate_guild_cache and bridge.trigger_reload."""
    mock_repo = _make_repo_mock(sample_doc)
    with patch('attu_server.api.admin.config_routes.ConfigRepository', return_value=mock_repo):
        r = client.patch(
            '/api/admin/guilds/test-guild/config/starboard.threshold',
            json={'value': 5},
            headers=auth,
        )
    assert r.status_code == 200
    mock_bridge.invalidate_guild_cache.assert_awaited_once_with(111)
    mock_bridge.trigger_reload.assert_awaited_once_with('guild', 111)


@pytest.mark.parametrize('value', [{'bad.id': None}, {'123': 456}, {'123': 'private-invalid-value'}, ['123']])
def test_invalid_board_exclusions_are_rejected_without_reload(client, sample_doc, mock_bridge, value):
    repo = _make_repo_mock(sample_doc)
    with patch('attu_server.api.admin.config_routes.ConfigRepository', return_value=repo):
        response = client.patch('/api/admin/guilds/test-guild/config/ccboard.migration_exclusions', json={'value': value}, headers=auth)
    assert response.status_code == 422
    assert 'migration_exclusions' in response.text
    assert 'private-invalid-value' not in response.text
    repo.update_guild_field.assert_not_awaited()
    mock_bridge.trigger_reload.assert_not_awaited()


def test_board_exclusions_preserve_string_ids(client, sample_doc, mock_bridge):
    repo = _make_repo_mock(sample_doc)
    pairs = {'9007199254740993': '9007199254740995', '9007199254740997': None}
    with patch('attu_server.api.admin.config_routes.ConfigRepository', return_value=repo):
        response = client.patch('/api/admin/guilds/test-guild/config/ccboard.migration_exclusions', json={'value': pairs}, headers=auth)
    assert response.status_code == 200
    repo.update_guild_field.assert_awaited_once_with(111, 'ccboard.migration_exclusions', pairs)
    mock_bridge.invalidate_guild_cache.assert_awaited_once_with(111)
    mock_bridge.trigger_reload.assert_awaited_once_with('guild', 111)


@pytest.mark.parametrize('valid', [True, False])
def test_standalone_bot_posts_require_string_ids(client, sample_doc, mock_bridge, valid):
    repo = _make_repo_mock(sample_doc)
    ids = ['9007199254740993'] if valid else [9007199254740993]
    with patch('attu_server.api.admin.config_routes.ConfigRepository', return_value=repo):
        response = client.patch('/api/admin/guilds/test-guild/config/ccboard.standalone_bot_posts', json={'value': ids}, headers=auth)
    if valid:
        assert response.status_code == 200
        repo.update_guild_field.assert_awaited_once_with(111, 'ccboard.standalone_bot_posts', ids)
        mock_bridge.trigger_reload.assert_awaited_once_with('guild', 111)
    else:
        assert response.status_code == 422
        repo.update_guild_field.assert_not_awaited()
        mock_bridge.trigger_reload.assert_not_awaited()


@pytest.mark.parametrize('value', [-6, None, 0, 6, -1.5, '-6', False])
def test_ccboard_negative_threshold(client, sample_doc, mock_bridge, value):
    repo = _make_repo_mock(sample_doc)
    with patch('attu_server.api.admin.config_routes.ConfigRepository', return_value=repo):
        response = client.patch('/api/admin/guilds/test-guild/config/ccboard.negative_threshold', json={'value': value}, headers=auth)
    if value in (-6, None):
        assert response.status_code == 200
        repo.update_guild_field.assert_awaited_once_with(111, 'ccboard.negative_threshold', value)
        mock_bridge.invalidate_guild_cache.assert_awaited_once_with(111)
        mock_bridge.trigger_reload.assert_awaited_once_with('guild', 111)
    else:
        assert response.status_code == 422
        assert 'negative_threshold' in response.text
        repo.update_guild_field.assert_not_awaited()
        mock_bridge.trigger_reload.assert_not_awaited()


@pytest.mark.parametrize('links', [{'100': '100'}, {'100': '200', '200': '300'}, {'100': '200', '200': '100'}, {'100': 200}, {'alice': '200'}, None])
def test_invalid_ccboard_account_links(client, sample_doc, mock_bridge, links):
    repo = _make_repo_mock(sample_doc)
    with patch('attu_server.api.admin.config_routes.ConfigRepository', return_value=repo):
        response = client.patch('/api/admin/guilds/test-guild/config/ccboard.account_links', json={'value': links}, headers=auth)
    assert response.status_code == 422
    assert 'account_links' in response.text
    repo.update_guild_field.assert_not_awaited()
    mock_bridge.trigger_reload.assert_not_awaited()


def test_ccboard_account_links(client, sample_doc, mock_bridge):
    repo = _make_repo_mock(sample_doc)
    links = {'9007199254740993': '9007199254740995', '9007199254740997': '9007199254740995'}
    with patch('attu_server.api.admin.config_routes.ConfigRepository', return_value=repo):
        response = client.patch('/api/admin/guilds/test-guild/config/ccboard.account_links', json={'value': links}, headers=auth)
    assert response.status_code == 200
    assert response.json()['value'] == links
    repo.update_guild_field.assert_awaited_once_with(111, 'ccboard.account_links', links)
    mock_bridge.invalidate_guild_cache.assert_awaited_once_with(111)
    mock_bridge.trigger_reload.assert_awaited_once_with('guild', 111)


@pytest.mark.parametrize(
    'change',
    [
        {'original_id': '201'},
        {'expected_post_id': None},
        {'expected_post_id': None, 'post_id': 200},
        {'expected_post_id': None, 'reply_to': 'unknown'},
        {'expected_post_id': None, 'merge_into': '100'},
        {'expected_post_id': None, 'merge_into': '201', 'post_id': None},
        {'expected_post_id': None, 'votes': {'12': {'emoji': '⭐', 'is_super': 'false'}}},
        {'expected_post_id': None, 'votes': {'12': {'emoji': '⭐', 'points': 10}}},
        {'expected_post_id': None, 'wrong_field': True},
    ],
)
def test_invalid_migration_overrides(client, sample_doc, mock_bridge, change):
    repo = _make_repo_mock(sample_doc)
    with patch('attu_server.api.admin.config_routes.ConfigRepository', return_value=repo):
        response = client.patch('/api/admin/guilds/test-guild/config/ccboard.migration_overrides', json={'value': {'100': change}}, headers=auth)
    assert response.status_code == 422
    assert 'migration_overrides' in response.text
    repo.update_guild_field.assert_not_awaited()
    mock_bridge.trigger_reload.assert_not_awaited()


def test_save_migration_overrides(client, sample_doc, mock_bridge):
    repo = _make_repo_mock(sample_doc)
    changes = {'9007199254740993': {'expected_post_id': None, 'votes': {'201': {'emoji': '⭐', 'is_super': True}, '202': None}}}
    with patch('attu_server.api.admin.config_routes.ConfigRepository', return_value=repo):
        response = client.patch('/api/admin/guilds/test-guild/config/ccboard.migration_overrides', json={'value': changes}, headers=auth)
    assert response.status_code == 200
    assert response.json()['value'] == changes
    repo.update_guild_field.assert_awaited_once_with(111, 'ccboard.migration_overrides', changes)
    mock_bridge.invalidate_guild_cache.assert_awaited_once_with(111)
    mock_bridge.trigger_reload.assert_awaited_once_with('guild', 111)


@pytest.mark.parametrize('names', [{'abc': 'User'}, {'123': 123}, {'123': ''}, {'123': '  '}, {'123': 'a\nb'}, {'123': 'x' * 81}, None])
def test_invalid_ccboard_display_names(client, sample_doc, mock_bridge, names):
    repo = _make_repo_mock(sample_doc)
    with patch('attu_server.api.admin.config_routes.ConfigRepository', return_value=repo):
        response = client.patch('/api/admin/guilds/test-guild/config/ccboard.display_names', json={'value': names}, headers=auth)
    assert response.status_code == 422
    assert 'display_names' in response.text
    repo.update_guild_field.assert_not_awaited()
    mock_bridge.trigger_reload.assert_not_awaited()


def test_ccboard_display_name_patch(client, sample_doc, mock_bridge):
    repo = _make_repo_mock(sample_doc)
    key = 'ccboard.display_names.9007199254740993'
    with patch('attu_server.api.admin.config_routes.ConfigRepository', return_value=repo):
        response = client.patch(f'/api/admin/guilds/test-guild/config/{key}', json={'value': 'Old Name'}, headers=auth)
    assert response.status_code == 200
    repo.update_guild_field.assert_awaited_once_with(111, key, 'Old Name')
    mock_bridge.invalidate_guild_cache.assert_awaited_once_with(111)
    mock_bridge.trigger_reload.assert_awaited_once_with('guild', 111)


async def test_intake_activation_requires_current_audit(client, sample_doc, mock_bridge):
    path = '/api/admin/guilds/test-guild/config/intake'
    repo = _make_repo_mock(sample_doc)
    policy = {'enabled': True, 'excluded': ['111001']}
    with patch('attu_server.api.admin.config_routes.ConfigRepository', return_value=repo):
        for value in (None, {'enabled': True}, {'enabled': True, 'excluded': [111001]}, {'enabled': True, 'excluded': ['999']}):
            assert client.patch(path, headers=auth, json={'value': value}).status_code == 422
        assert client.patch(path + '.enabled', headers=auth, json={'value': True}).status_code == 422
        mock_bridge.post_op = AsyncMock(return_value={'ok': False, 'guild_id': '111'})
        assert client.patch(path, headers=auth, json={'value': policy}).status_code == 409
        repo.update_guild_field.assert_not_awaited()
        mock_bridge.trigger_reload.assert_not_awaited()
        mock_bridge.post_op.return_value['ok'] = True
        response = client.patch(path, headers=auth, json={'value': policy})
        assert response.json()['value'] == policy
        mock_bridge.post_op.assert_awaited_with('/bridge/ops/permissions', {'guild_id': '111', 'intake_excluded': ['111001']})
        repo.update_guild_field.assert_awaited_once_with(111, 'intake', policy)
        mock_bridge.invalidate_guild_cache.assert_awaited_once_with(111)
        mock_bridge.trigger_reload.assert_awaited_once_with('guild', 111)
        assert client.patch(path, headers=auth, json={'value': {'enabled': False, 'excluded': []}}).status_code == 200
        assert mock_bridge.post_op.await_count == 2


@pytest.mark.parametrize(('key', 'value'), [('channels.general', '999'), ('roles.bot_color', '111001'), ('channels.lore_channels', ['111001', '999']), ('roles', {'announcements': '999'}), ('ccboard.channel_id', 999)])
def test_foreign_guild_destinations_rejected(client, sample_doc, mock_bridge, key, value):
    repo = _make_repo_mock(sample_doc)
    with patch('attu_server.api.admin.config_routes.ConfigRepository', return_value=repo):
        result = client.patch(f'/api/admin/guilds/test-guild/config/{key}', headers=auth, json={'value': value})
    assert result.status_code == 422
    repo.update_guild_field.assert_not_called()
    mock_bridge.trigger_reload.assert_not_called()


def test_retention_requires_inventory_review(client, sample_doc, mock_bridge):
    path = '/api/admin/guilds/test-guild/config/retention'
    mock_bridge.post_op = AsyncMock(return_value={'guild_id': '111', 'reviewed': False})
    repo = _make_repo_mock(sample_doc)
    with patch('attu_server.api.admin.config_routes.ConfigRepository', return_value=repo):
        assert client.patch(path, headers=auth, json={'value': '30/90'}).status_code == 409
        repo.update_guild_field.assert_not_called()
        mock_bridge.post_op.return_value['reviewed'] = True
        assert client.patch(path, headers=auth, json={'value': '30/90'}).status_code == 200
        repo.update_guild_field.assert_awaited_once_with(111, 'retention', '30/90')
        mock_bridge.trigger_reload.assert_awaited_once_with('guild', 111)
        mock_bridge.invalidate_guild_cache.assert_awaited_once_with(111)
        assert client.patch(path, headers=auth, json={'value': 'indefinite'}).status_code == 200
        assert mock_bridge.post_op.await_count == 2


def test_profile_preview_override_and_reset(client, sample_doc, mock_bridge):
    repo = _make_repo_mock(sample_doc)
    base = '/api/admin/guilds/test-guild/config'
    sample_doc.profile = 'playground'
    with patch('attu_server.api.admin.config_routes.ConfigRepository', return_value=repo):
        view = client.get(f'{base}/profiles', headers=auth).json()['value']
        assert view['effective']['welcome'] == 'Welcome to the Playground! {user}!'
        assert set(view['profiles']) == {'attu', 'playground', 'default'}
        url = f'{base}/messages.welcome'
        for bad in ('{user.id}', '{user!r}', '{user:10000}', '{other}', '@everyone {user}', '{user}{user}', '{'):
            assert client.patch(url, headers=auth, json={'value': bad}).status_code == 422
        repo.update_guild_field.assert_not_called()
        assert client.patch(url, headers=auth, json={'value': 'hello {user}'}).status_code == 200
        repo.update_guild_field.assert_awaited_once_with(111, 'messages.welcome', 'hello {user}')
        assert client.patch(url, headers=auth, json={'value': None}).status_code == 200
        repo.reset_message.assert_awaited_once_with(111, 'welcome')
        assert mock_bridge.invalidate_guild_cache.await_count == mock_bridge.trigger_reload.await_count == 2


def test_wiki_patch_validates_installation_without_echoing_secrets(client, sample_doc, mock_bridge):
    repo = _make_repo_mock(sample_doc)
    url = '/api/admin/guilds/test-guild/config/wiki'
    public = {'endpoint': 'https://en.wikipedia.org/w/'}
    with patch('attu_server.api.admin.config_routes.ConfigRepository', return_value=repo):
        for bad in (dict(public, credentials='attu'), dict(public, key='private-canary'), dict(public, update_year=True), {'endpoint': 'https://en.wikipedia.org/'}, {'endpoint': 'https://en.wikipedia.org/w/?q=x'}):
            result = client.patch(url, headers=auth, json={'value': bad})
            assert result.status_code == 422
            assert 'private-canary' not in result.text
        repo.update_guild_field.assert_not_awaited()
        assert client.patch(url, headers=auth, json={'value': public}).status_code == 200
        mock_bridge.trigger_reload.assert_awaited_once_with('guild', 111)
        mock_bridge.invalidate_guild_cache.assert_awaited_once_with(111)
