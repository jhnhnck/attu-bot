# SPDX-License-Identifier: Apache-2.0
"""tests.conftest | shared fixtures and test infrastructure for the test suite."""

import os
import time as _time
import uuid
from pathlib import Path


# set timezone before any nova_core imports (NovaConfig reads TZ in __init__)
os.environ['TZ'] = 'UTC'
_time.tzset()

# same reason: NovaConfig reads ATTU_CONFIG_FILE in __init__, before any fixture
# could set it. default to the checked-in dummy config so integration tests can
# call on_init() without real secrets; a real ATTU_CONFIG_FILE (e.g. local dev
# with actual .secrets/attu-bot.toml) still takes precedence if already set.
os.environ.setdefault('ATTU_CONFIG_FILE', str(Path(__file__).parent / 'fixtures' / 'test-attu-bot.toml'))


def _align_fixture_db_url() -> None:
    """point the fixture config's [database] url at TEST_DB_URL when one is set.

    integration tests reach the database through `config.on_init()`, which reads
    the toml directly rather than TEST_DB_URL, so the fixture's hardcoded
    localhost url is the only address they ever try. that resolves on a dev host
    but not inside the compose `tests` service, where mongo lives at another
    hostname - pymongo then blocks on server selection until the suite times out.
    rewrite a temp copy so both paths agree on where the database is.
    """
    db_url = os.environ.get('TEST_DB_URL')
    if not db_url:
        return
    src = Path(os.environ['ATTU_CONFIG_FILE'])
    if not src.exists() or src.name != 'test-attu-bot.toml':
        return  # a real config was supplied; never rewrite it

    import tempfile

    import tomlkit

    doc = tomlkit.parse(src.read_text())
    doc['database']['url'] = db_url  # pyright: ignore[reportIndexIssue]
    dest = Path(tempfile.mkdtemp(prefix='attu-test-config-')) / src.name
    dest.write_text(tomlkit.dumps(doc))
    os.environ['ATTU_CONFIG_FILE'] = str(dest)


_align_fixture_db_url()

# configure logging before any repo import so module-level loggers see the right
# handlers/processors. tests don't run an app entrypoint, so without this call
# the first emit binds to structlog's default config instead of ours.
from attu_logging import configure as _configure_logging


_configure_logging()

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
import tomlkit

from nova_core.client.core import config
from nova_core.config import GuildChannels, GuildConfig, GuildEntry, GuildEpoch, GuildRoles, GuildUsers


test_guild = 1234567890
test_user = 9876543210
test_channel = 5555555555


@pytest.fixture(autouse=True)
def _block_network_for_unit_tests(request):
    """Block real TCP/UDP connect() in unit tests.

    Why: unit tests must not touch the network. If a mock patch silently misses
    its target (e.g. patches a re-export shim instead of the original symbol),
    a real client can be constructed and its background tasks then hammer real
    services. We hit this with pymongo's AsyncMongoClient - patching the wrong
    import path leaked live monitor tasks pointed at production MongoDB.
    """
    if 'unit' not in request.keywords:
        yield
        return

    import socket

    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    inet_families = (socket.AF_INET, socket.AF_INET6)

    def _blocked_connect(self, address, *args, **kwargs):
        if self.family in inet_families:
            raise RuntimeError(f'unit test attempted real network connection to {address!r}. a mock patch is likely targeting the wrong import path - patch the symbol where it is *used*, not where it is re-exported.')
        return real_connect(self, address, *args, **kwargs)

    def _blocked_connect_ex(self, address, *args, **kwargs):
        if self.family in inet_families:
            raise RuntimeError(f'unit test attempted real network connect_ex to {address!r}')
        return real_connect_ex(self, address, *args, **kwargs)

    socket.socket.connect = _blocked_connect
    socket.socket.connect_ex = _blocked_connect_ex
    try:
        yield
    finally:
        socket.socket.connect = real_connect
        socket.socket.connect_ex = real_connect_ex


@pytest.fixture(autouse=True)
def restore_config_state():
    """Restore the config singleton state after each test.

    Several fixtures mutate the global config singleton (replacing load_guild,
    load_globals, config_repo, guilds, authorized_guilds, setting the init event)
    without teardown. This fixture prevents those mutations from bleeding into
    later tests.
    """
    # avoid restoring loop-bound repo/client objects across tests
    skip_restore_keys = {'config_repo'}
    saved_attrs = {k: v for k, v in vars(config).items() if k not in skip_restore_keys}
    # copy mutable collections that many tests mutate in-place
    saved_guilds = dict(config.guilds)
    saved_authorized_guilds = set(config.authorized_guilds)
    saved_valid_guilds = list(config.valid_guilds)
    saved_owner_ids = set(config.owner_ids)
    # event states must be saved separately - the events dict is mutated in-place
    saved_events = {k: v.is_set() for k, v in config._events.items()}

    # ensure tests always have a valid theme with default emoji IDs
    if config.theme is None:
        from nova_core.config import BotTheme

        config.theme = BotTheme(
            ui_emojis={
                'rockball': 1308981475114225694,
                'rockball_player': 1308977543034048552,
                'crackerpeaty': 1214140141245825024,
                'tieteran_wave': 1308636215930654801,
            },
        )

    yield

    # remove any instance attrs added during the test (e.g. load_guild=AsyncMock())
    for key in list(vars(config)):
        if key not in saved_attrs and key not in skip_restore_keys:
            delattr(config, key)

    # restore any attrs that were replaced (identified by object identity)
    for key, val in saved_attrs.items():
        if vars(config).get(key) is not val:
            setattr(config, key, val)

    config.guilds.clear()
    config.guilds.update(saved_guilds)
    config.authorized_guilds.clear()
    config.authorized_guilds.update(saved_authorized_guilds)
    config.valid_guilds[:] = saved_valid_guilds
    config.owner_ids.clear()
    config.owner_ids.update(saved_owner_ids)

    # clear repo/db handles that may be bound to a different event loop
    config.config_repo = None
    from nova_core.client.core import db
    from nova_core.starboard import handlers as _starboard_module

    db.client = None
    db.db = None
    _starboard_module._starboard_repo = None

    for k, was_set in saved_events.items():
        ev = config._events.get(k)
        if ev is None:
            continue
        if was_set and not ev.is_set():
            ev.set()
        elif not was_set and ev.is_set():
            ev.clear()


@pytest.fixture
def make_guild():
    """Factory fixture: creates a GuildConfig with a custom epoch and registers it in config."""
    created = []

    def _make(guild_id=test_guild, **epoch_kwargs):
        defaults = {
            'time': 1704067200,  # 2024-01-01 00:00:00 UTC
            'year': 1,
            'length': 14,
            'paused': False,
            'rollover_minutes': 1020,  # 17:00
        }
        defaults.update(epoch_kwargs)

        cfg = GuildConfig(
            id=guild_id,
            channels=GuildChannels(),
            epoch=GuildEpoch(**defaults),
            roles=GuildRoles(),
            users=GuildUsers(),
        )

        config.guilds[guild_id] = cfg
        config.authorized_guilds.add(guild_id)
        if guild_id not in config.valid_guilds:
            config.valid_guilds.append(guild_id)
        # register as primary guild entry so get_guild_by_role('primary') resolves
        if not any(e.id == guild_id for e in config.guild_entries):
            config.guild_entries.append(GuildEntry(id=guild_id, role='primary'))
        created.append(guild_id)
        return cfg

    yield _make

    # cleanup
    for gid in created:
        config.guilds.pop(gid, None)
        config.authorized_guilds.discard(gid)
        if gid in config.valid_guilds:
            config.valid_guilds.remove(gid)
        config.guild_entries = [e for e in config.guild_entries if e.id != gid]


@pytest.fixture
def guild(make_guild):
    """Default guild config: epoch 2024-01-01, year 1, 14-day years, rollover 17:00 UTC."""
    return make_guild()


@pytest.fixture
def mock_ctx_factory():
    """Factory fixture: creates a mock ApplicationContext for command testing."""

    def _make_ctx(
        guild_id=test_guild,
        user_id=test_user,
        channel_id=test_channel,
        is_owner=False,
        channel_name='test-channel',
        channel_type=None,
    ):
        """Create a mock ApplicationContext with configurable properties.

        Args:
            guild_id: Guild ID for ctx.guild.id
            user_id: User ID for ctx.user.id / ctx.author.id
            channel_id: Channel ID for ctx.channel.id
            is_owner: Whether user should be treated as bot owner
            channel_name: Name of the channel
            channel_type: discord.ChannelType or None for text channel

        Returns:
            Mock ApplicationContext with .respond() call tracking
        """
        from discord.enums import ChannelType

        ctx = MagicMock()
        ctx.respond = AsyncMock()
        ctx.edit = AsyncMock()
        ctx.defer = AsyncMock()

        ctx.guild = MagicMock()
        ctx.guild.id = guild_id
        ctx.guild.name = 'Test Guild'
        ctx.guild.get_channel = MagicMock()
        ctx.guild.get_channel_or_thread = MagicMock()

        ctx.user = MagicMock()
        ctx.user.id = user_id
        ctx.user.global_name = 'TestUser'
        ctx.user.mention = f'<@{user_id}>'
        ctx.author = ctx.user  # alias

        ctx.channel = MagicMock()
        ctx.channel.id = channel_id
        ctx.channel.name = channel_name
        ctx.channel.type = channel_type if channel_type is not None else ChannelType.text

        ctx.bot = MagicMock()
        ctx.bot.get_guild = MagicMock(return_value=ctx.guild)
        ctx.bot.user = MagicMock()
        ctx.bot.user.id = 1111111111

        ctx.command = MagicMock()
        ctx.command.name = 'test_command'

        # interaction (for commands that call original_response() after respond())
        mock_message = MagicMock()
        mock_message.id = 9999999999
        mock_message.channel = ctx.channel
        mock_message.edit = AsyncMock()
        ctx.interaction = MagicMock()
        ctx.interaction.original_response = AsyncMock(return_value=mock_message)
        ctx.interaction.edit_original_response = AsyncMock()
        ctx.interaction.delete_original_response = AsyncMock()

        # convenience ids (pycord exposes these directly on ctx)
        ctx.guild_id = guild_id
        ctx.channel_id = channel_id

        ctx._is_owner = is_owner

        ctx._responses = []

        async def track_respond(*args, **kwargs):
            ctx._responses.append({'args': args, 'kwargs': kwargs})

        ctx.respond = AsyncMock(side_effect=track_respond)

        return ctx

    return _make_ctx


@pytest.fixture
def mock_ctx(mock_ctx_factory):
    """Default mock ApplicationContext."""
    return mock_ctx_factory()


# --- Database and Repository Mocking Fixtures ---


@pytest.fixture
def mock_db():
    """Mock database instance for testing.

    Use this when you need to mock the database connection itself.
    Provides clean context management without nested `with` statements.

    Example:
        def test_something(mock_db):
            with patch('nova_core.client.core.db.get_db', return_value=mock_db):
                # your test code
                pass
    """
    return MagicMock()


@pytest.fixture
def mock_db_and_repos():
    """Mock database and reset repository instances.

    This fixture mocks the database and resets module-level repository instances,
    using a flat context manager pattern instead of nested `with` statements.

    Example:
        def test_something(mock_db_and_repos):
            # database is mocked and repos are reset
            pass
    """
    mock_database = MagicMock()

    with patch('nova_core.client.core.db.get_db', return_value=mock_database), patch('nova_core.client.years._year_repo', None), patch('nova_core.client.markers._marker_repo', None):
        yield mock_database


@pytest.fixture
def mock_year_repo():
    """Mock year repository for isolated testing.

    This fixture mocks the _get_repo() function in years.py, which is the
    preferred approach as it mocks the interface rather than internal state.

    Example:
        @pytest.mark.asyncio
        async def test_year_get(mock_year_repo):
            mock_year_repo.get = AsyncMock(return_value=some_doc)
            result = await Year.get(test_guild, 1)
            assert result is not None
    """
    repo = AsyncMock()
    with patch('nova_core.client.years._get_repo', return_value=repo):
        yield repo


@pytest.fixture
def mock_marker_repo():
    """Mock marker repository for isolated testing.

    This fixture mocks the _get_repo() function in markers.py.

    Example:
        @pytest.mark.asyncio
        async def test_marker_get(mock_marker_repo):
            mock_marker_repo.get = AsyncMock(return_value=some_doc)
            result = await YearMarker.get(channel_id, 1)
            assert result is not None
    """
    repo = AsyncMock()
    with patch('nova_core.client.markers._get_repo', return_value=repo):
        yield repo


@pytest.fixture
def mock_all_repos():
    """Mock both year and marker repositories for integrated testing.

    Returns a dict with 'year' and 'marker' keys containing the mocked repos.
    This avoids nested context managers when testing code that uses both repos.

    Example:
        @pytest.mark.asyncio
        async def test_rollover(mock_all_repos):
            mock_all_repos['year'].get_latest = AsyncMock(return_value=year_doc)
            mock_all_repos['marker'].get = AsyncMock(return_value=marker_doc)
            # test code using both repos
    """
    year_repo = AsyncMock()
    marker_repo = AsyncMock()

    with patch('nova_core.client.years._get_repo', return_value=year_repo), patch('nova_core.client.markers._get_repo', return_value=marker_repo):
        yield {'year': year_repo, 'marker': marker_repo}


# --- Year Model Fixtures ---


@pytest.fixture
def make_year_doc():
    """Factory fixture: creates a YearDocument for testing.

    Example:
        def test_something(make_year_doc):
            doc = make_year_doc(year=5, start_time=1700000000)
            assert doc.year == 5
    """

    def _make(guild=test_guild, year=1, start_time=1704067200, end_time=1705276800, duration=14, notes=''):
        from nova_core.database.models import YearDocument

        return YearDocument(
            guild=guild,
            year=year,
            start_time=start_time,
            end_time=end_time,
            duration=duration,
            notes=notes,
        )

    return _make


# --- Component Test Infrastructure (real MongoDB, isolated per-test collections) ---


def _read_db_config() -> tuple[str, str]:
    """read database url and name from the toml config, falling back to localhost defaults."""
    if url := os.environ.get('TEST_DB_URL'):
        db_name = url.rsplit('/', 1)[-1].split('?', 1)[0] or 'doombot'
        return url, db_name
    config_path = Path(os.environ.get('ATTU_CONFIG_FILE', './.secrets/attu-bot.toml'))
    if config_path.exists():
        with config_path.open() as f:
            raw = tomlkit.load(f)
        return str(raw['database']['url']), str(raw['database']['name'])  # pyright: ignore[reportIndexIssue]
    return 'mongodb://localhost:27017', 'doombot'


class _PrefixedDB:
    """wraps a pymongo AsyncDatabase, prepending a per-test prefix to every collection name."""

    def __init__(self, real_db, prefix: str):
        self._db = real_db
        self._prefix = prefix
        self._used: list[str] = []

    def __getitem__(self, name: str):
        prefixed = f'{self._prefix}_{name}'
        if prefixed not in self._used:
            self._used.append(prefixed)
        return self._db[prefixed]

    def __getattr__(self, name: str):
        return getattr(self._db, name)

    async def cleanup(self):
        for col in self._used:
            await self._db[col].drop()


@pytest_asyncio.fixture
async def component_db():
    """connect to the live mongodb and wrap it with a per-test collection prefix.

    each test gets uniquely-named collections that are dropped at teardown.
    mark tests that use this with pytest.mark.component.
    """
    from pymongo import AsyncMongoClient

    url, db_name = _read_db_config()
    client = AsyncMongoClient(url, serverSelectionTimeoutMS=5000)
    prefix = f'test_{uuid.uuid4().hex[:10]}'
    wrapped = _PrefixedDB(client[db_name], prefix)
    yield wrapped
    await wrapped.cleanup()
    await client.close()


@pytest.fixture
def make_year():
    """Factory fixture: creates a Year instance for testing.

    Example:
        def test_something(make_year):
            year = make_year(year=5, start_time=1700000000)
            assert year.year == 5
    """

    def _make(guild=test_guild, year=1, start_time=1704067200, end_time=1705276800, duration=14, notes=''):
        from nova_core.client.years import Year

        return Year(
            guild=guild,
            year=year,
            start_time=start_time,
            end_time=end_time,
            duration=duration,
            notes=notes,
        )

    return _make


@pytest.fixture
def capture_structlog():
    """yield a list of structlog event_dicts captured for the duration of the test.

    each call to a structlog logger appends one dict with the `event` message and any bound
    kwargs/contextvars. use to assert on log content without inspecting rendered strings.
    """
    import structlog.testing

    with structlog.testing.capture_logs() as captured:
        yield captured


@pytest.fixture
def public_channels(monkeypatch):
    """supply cached public text channels for tests which exercise board access checks."""
    import discord

    from nova_core.client import intake

    guild = MagicMock(id=test_guild, unavailable=False)

    def resolve(channel_id):
        channel = MagicMock(spec=discord.TextChannel, id=channel_id, guild=guild)
        channel.permissions_for.return_value = discord.Permissions(view_channel=True, read_message_history=True)
        return channel

    monkeypatch.setattr(intake.bot, 'get_channel', resolve)
    return resolve


@pytest.fixture
def guild_pair(make_guild, monkeypatch):
    """isolate the two roles from any guilds already configured in the process."""
    monkeypatch.setattr(config, 'guild_entries', [])
    monkeypatch.setattr(config, 'authorized_guilds', set())
    monkeypatch.setattr(config, 'valid_guilds', [])
    primary = make_guild(guild_id=111)
    secondary = make_guild(guild_id=222)
    config.guild_entries[-1].role = 'secondary'
    return primary, secondary
