# SPDX-License-Identifier: Apache-2.0
"""tests.python.unit.test_ccboard_manager | unit tests for the ccboard manager task."""

from unittest.mock import AsyncMock, MagicMock, patch

import discord
import pytest
from freezegun import freeze_time

from attu_models import MessageAuthor, MessageContent, MessageDocument, MessageRefs
from nova_core.ccboard.documents import BoardEntryDocument
from nova_core.ccboard.manager import ManagerTask, _lowest_positive_emoji, _sweep_message
from nova_core.config import GuildCCBoard


# --- constants ---

guild_id = 1234567890
channel_id = 5555555555
ccboard_channel_id = 4444444444
message_id = 111000111000111000
post_id = 222000222000222000
new_post_id = 333000333000333000
author_id = 573360359566737409


# --- fixtures ---


@pytest.fixture(autouse=True)
def _stub_bot(monkeypatch, guild, public_channels):
    """stub nova_core.client.core.bot for builder + manager"""

    class _StubBot:
        def get_user(self, _user_id):
            return None

        def get_channel(self, _channel_id):
            return None

        async def fetch_channel(self, _channel_id):
            return None

    import nova_core.client.core as core_module

    monkeypatch.setattr(core_module, 'bot', _StubBot(), raising=False)


def _make_msg() -> MessageDocument:
    return MessageDocument(
        message_id=message_id,
        guild_id=guild_id,
        channel_id=channel_id,
        author=MessageAuthor(id=author_id, name='TestUser', bot=False),
        content=MessageContent(text='hello world'),
        refs=MessageRefs(),
        created_at=1704067200,
    )


def _make_entry(
    *,
    starboard_message_id: int | None = None,
    positive_points: int = 4,
    net_points: int = 4,
    reply_created: bool = False,
    effective_author_id: int | None = None,
) -> BoardEntryDocument:
    return BoardEntryDocument(
        message_id=message_id,
        channel_id=channel_id,
        guild_id=guild_id,
        author_id=author_id,
        effective_author_id=effective_author_id,
        starboard_message_id=starboard_message_id,
        net_points=net_points,
        positive_points=positive_points,
        reply_created=reply_created,
        snapshot=_make_msg(),
    )


def _make_cfg(**overrides) -> GuildCCBoard:
    defaults = {
        'enabled': True,
        'channel_id': ccboard_channel_id,
        'emojis': {'⭐': 1, '✨': 2, '💀': -1},
        'super_bonus': 1,
        'threshold': 2,
        'points_label': 'stars',
        'positive_color': '#EEDD20',
        'negative_color': '#DD2020',
    }
    defaults.update(overrides)
    return GuildCCBoard(**defaults)


def _patched_repo() -> MagicMock:
    """build a mock entry repo with the methods the manager calls"""
    repo = MagicMock()
    repo.set_starboard_message = AsyncMock()
    repo.set_reply_created = AsyncMock()
    repo.mark_synced = AsyncMock()
    repo.recent_authors = AsyncMock(return_value=[])
    repo.find_settled = AsyncMock(return_value=[])
    return repo


def _patched_channel() -> MagicMock:
    """build a mock discord channel returning controllable partial messages"""
    channel = MagicMock()
    channel.guild.id = guild_id
    channel.send = AsyncMock()
    channel.get_partial_message = MagicMock()
    channel.fetch_message = AsyncMock(return_value=MagicMock(author=MagicMock(id=9)))
    return channel


def _stub_get_channel(channel) -> MagicMock:
    """build a bot mock whose get_channel returns the supplied channel"""
    bot = MagicMock()
    bot.get_channel = MagicMock(return_value=channel)
    bot.fetch_channel = AsyncMock(return_value=channel)
    return bot


# --- helper tests ---


def test_lowest_positive_emoji_picks_smallest_positive():
    cfg = _make_cfg(emojis={'⭐': 1, '✨': 2, '💀': -1})
    assert _lowest_positive_emoji(cfg) == '⭐'


def test_lowest_positive_emoji_returns_none_when_no_positives():
    cfg = _make_cfg(emojis={'💀': -1})
    assert _lowest_positive_emoji(cfg) is None


def test_sweep_message_only_at_3_5_11():
    assert _sweep_message(2, author_id) is None
    assert _sweep_message(3, author_id) is not None
    assert _sweep_message(4, author_id) is None
    assert _sweep_message(5, author_id) is not None
    assert _sweep_message(11, author_id) is not None
    assert _sweep_message(12, author_id) is None


def test_sweep_message_text_contains_user_mention():
    text = _sweep_message(3, author_id)
    assert text is not None
    assert f'<@{author_id}>' in text
    assert 'sweaps' in text


# --- _sync_post tests ---


@pytest.mark.asyncio
@pytest.mark.parametrize('points', [0, 1])
async def test_below_threshold_keeps_post_and_updates_score(points):
    entry = _make_entry(starboard_message_id=post_id, positive_points=points, net_points=points)
    repo = _patched_repo()
    channel = _patched_channel()
    post = AsyncMock()
    channel.get_partial_message.return_value = post

    with patch('nova_core.ccboard.manager._get_entry_repo', return_value=repo), patch('nova_core.client.core.bot', _stub_get_channel(channel)):
        await ManagerTask()._sync_post(entry, _make_cfg())

    channel.get_partial_message.assert_called_once_with(post_id)
    post.edit.assert_awaited_once()
    assert post.edit.await_args.kwargs['content'].startswith(f'**{points} stars** | ')
    post.delete.assert_not_awaited()
    repo.set_starboard_message.assert_not_awaited()
    channel.send.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('status', [403, 404])
async def test_below_threshold_does_not_send_replacements(status):
    entry = _make_entry(starboard_message_id=post_id, positive_points=1, net_points=1)
    repo = _patched_repo()
    channel = _patched_channel()
    error = discord.Forbidden if status == 403 else discord.NotFound
    post = AsyncMock()
    post.edit.side_effect = error(MagicMock(status=status), 'unavailable')
    channel.get_partial_message.return_value = post

    with patch('nova_core.ccboard.manager._get_entry_repo', return_value=repo), patch('nova_core.client.core.bot', _stub_get_channel(channel)):
        await ManagerTask()._sync_post(entry, _make_cfg())

    post.delete.assert_not_awaited()
    channel.send.assert_not_awaited()
    if status == 404:
        repo.set_starboard_message.assert_awaited_once_with(message_id, None)
    else:
        repo.set_starboard_message.assert_not_awaited()


@pytest.mark.asyncio
async def test_below_threshold_no_post_does_nothing():
    """positive_points < threshold and no post -> nothing to do"""
    entry = _make_entry(starboard_message_id=None, positive_points=1, net_points=1)
    cfg = _make_cfg(threshold=2)

    repo = _patched_repo()
    channel = _patched_channel()
    bot = _stub_get_channel(channel)
    task = ManagerTask()

    with patch('nova_core.ccboard.manager._get_entry_repo', return_value=repo), patch('nova_core.client.core.bot', bot):
        await task._sync_post(entry, cfg)

    repo.set_starboard_message.assert_not_called()
    channel.send.assert_not_called()


@pytest.mark.asyncio
async def test_above_threshold_no_post_creates_post():
    """positive_points >= threshold and no post -> build embeds, send, store id, react"""
    entry = _make_entry(starboard_message_id=None, positive_points=4, net_points=4)
    cfg = _make_cfg(threshold=2)

    repo = _patched_repo()
    channel = _patched_channel()
    sent = MagicMock()
    sent.id = new_post_id
    sent.add_reaction = AsyncMock()
    sent.delete = AsyncMock()
    channel.send.return_value = sent

    bot = _stub_get_channel(channel)
    task = ManagerTask()

    with patch('nova_core.ccboard.manager._get_entry_repo', return_value=repo), patch('nova_core.client.core.bot', bot):
        await task._sync_post(entry, cfg)

    channel.send.assert_awaited_once()
    repo.set_starboard_message.assert_awaited_once_with(message_id, new_post_id)
    sent.add_reaction.assert_awaited_once_with('⭐')


@pytest.mark.asyncio
async def test_above_threshold_post_exists_edits_in_place():
    """positive_points >= threshold and post exists -> edit existing"""
    entry = _make_entry(starboard_message_id=post_id, positive_points=4, net_points=4)
    cfg = _make_cfg(threshold=2)

    repo = _patched_repo()
    channel = _patched_channel()
    partial = MagicMock()
    partial.edit = AsyncMock()
    channel.get_partial_message.return_value = partial

    bot = _stub_get_channel(channel)
    task = ManagerTask()

    with patch('nova_core.ccboard.manager._get_entry_repo', return_value=repo), patch('nova_core.client.core.bot', bot):
        await task._sync_post(entry, cfg)

    partial.edit.assert_awaited_once()
    channel.send.assert_not_called()
    repo.set_starboard_message.assert_not_called()


@pytest.mark.asyncio
async def test_missing_post_waits_for_chronological_batch(guild, public_channels):
    """a deleted post and an unlinked original must be sorted together before sending."""
    entry = _make_entry(starboard_message_id=post_id)
    older = _make_entry()
    older.message_id = older.snapshot.message_id = message_id - 1
    repo = _patched_repo()
    entry.is_dirty = older.is_dirty = True
    repo.find_settled.side_effect = [[], [entry], [older, entry], []]
    repo.get = AsyncMock(side_effect=[entry, older, entry])
    channel = _patched_channel()
    channel.get_partial_message.return_value.edit = AsyncMock(side_effect=discord.NotFound(MagicMock(status=404), 'gone'))
    channel.send.side_effect = [AsyncMock(id=new_post_id), AsyncMock(id=new_post_id + 1)]
    task = ManagerTask()
    task._applied_links[guild_id] = {}

    with (
        patch('nova_core.ccboard.manager._get_entry_repo', return_value=repo),
        patch('nova_core.client.core.bot', _stub_get_channel(channel)),
        patch('nova_core.ccboard.manager.config', authorized_guilds=[guild_id]) as config,
    ):
        config.guild.return_value.ccboard = _make_cfg()
        await task.run()
        repo.set_starboard_message.assert_awaited_once_with(message_id, None)
        repo.mark_synced.assert_not_awaited()
        channel.send.assert_not_awaited()
        await task.run()

    assert [call.args for call in repo.set_starboard_message.await_args_list] == [
        (message_id, None),
        (older.message_id, new_post_id),
        (message_id, new_post_id + 1),
    ]
    assert [call.args[0] for call in repo.mark_synced.await_args_list] == [older.message_id, message_id]


@pytest.mark.asyncio
async def test_create_db_write_failure_deletes_orphan():
    """post-create db write fails -> delete the orphan discord message and re-raise"""
    entry = _make_entry(starboard_message_id=None, positive_points=4, net_points=4)
    cfg = _make_cfg(threshold=2)

    repo = _patched_repo()
    repo.set_starboard_message.side_effect = RuntimeError('db down')
    channel = _patched_channel()
    sent = MagicMock()
    sent.id = new_post_id
    sent.add_reaction = AsyncMock()
    sent.delete = AsyncMock()
    channel.send.return_value = sent

    bot = _stub_get_channel(channel)
    task = ManagerTask()

    with patch('nova_core.ccboard.manager._get_entry_repo', return_value=repo), patch('nova_core.client.core.bot', bot), pytest.raises(RuntimeError):
        await task._sync_post(entry, cfg)

    sent.delete.assert_awaited_once()


@pytest.mark.asyncio
async def test_edit_forbidden_sends_reply():
    """discord.Forbidden on edit and no prior reply -> send reply, mark reply_created"""
    entry = _make_entry(starboard_message_id=post_id, positive_points=4, net_points=4, reply_created=False)
    cfg = _make_cfg(threshold=2)

    repo = _patched_repo()
    channel = _patched_channel()
    partial = MagicMock()
    partial.edit = AsyncMock(side_effect=discord.Forbidden(MagicMock(status=403), 'no'))
    channel.get_partial_message.return_value = partial

    new_msg = MagicMock()
    new_msg.id = new_post_id
    new_msg.add_reaction = AsyncMock()
    channel.send.return_value = new_msg

    bot = _stub_get_channel(channel)
    task = ManagerTask()

    with patch('nova_core.ccboard.manager._get_entry_repo', return_value=repo), patch('nova_core.client.core.bot', bot):
        await task._sync_post(entry, cfg)

    channel.send.assert_awaited_once()
    repo.set_starboard_message.assert_any_await(message_id, new_post_id)
    repo.set_reply_created.assert_awaited_once_with(message_id)


async def test_forbidden_edit_preserves_own_post():
    entry = _make_entry(starboard_message_id=post_id, positive_points=4, net_points=4)
    channel = _patched_channel()
    bot = _stub_get_channel(channel)
    bot.user.id = 9
    repo = _patched_repo()
    with (
        patch('nova_core.ccboard.manager._get_entry_repo', return_value=repo),
        patch('nova_core.client.core.bot', bot),
        patch('nova_core.ccboard.manager.edit_post', side_effect=discord.Forbidden(MagicMock(status=403), 'no')),
        pytest.raises(discord.Forbidden),
    ):
        await ManagerTask()._sync_post(entry, _make_cfg())
    channel.send.assert_not_called()
    repo.set_starboard_message.assert_not_called()


# --- sweep tests ---


@pytest.mark.asyncio
async def test_sweep_at_3_sends_announcement():
    """credited author has streak of exactly 3 -> sweep embed sent"""
    entry = _make_entry(starboard_message_id=None, positive_points=4)
    cfg = _make_cfg()

    repo = _patched_repo()
    repo.recent_authors.return_value = [author_id, author_id, author_id, 999, 888]
    channel = _patched_channel()
    channel.send.return_value = MagicMock(id=new_post_id, add_reaction=AsyncMock(), delete=AsyncMock())

    task = ManagerTask()
    bot = _stub_get_channel(channel)

    with patch('nova_core.ccboard.manager._get_entry_repo', return_value=repo), patch('nova_core.client.core.bot', bot):
        await task._announce_sweep(entry, cfg, channel)

    # one send for the sweep embed
    channel.send.assert_awaited_once()
    kwargs = channel.send.await_args.kwargs
    assert 'embed' in kwargs
    sent_embed = kwargs['embed']
    assert isinstance(sent_embed, discord.Embed)
    assert sent_embed.description is not None
    assert 'sweaps' in sent_embed.description


@pytest.mark.asyncio
async def test_sweep_at_5_sends_announcement():
    entry = _make_entry()
    cfg = _make_cfg()
    repo = _patched_repo()
    repo.recent_authors.return_value = [author_id] * 5 + [999]
    channel = _patched_channel()
    task = ManagerTask()
    bot = _stub_get_channel(channel)

    with patch('nova_core.ccboard.manager._get_entry_repo', return_value=repo), patch('nova_core.client.core.bot', bot):
        await task._announce_sweep(entry, cfg, channel)

    channel.send.assert_awaited_once()


@pytest.mark.asyncio
async def test_sweep_at_11_sends_announcement():
    entry = _make_entry()
    cfg = _make_cfg()
    repo = _patched_repo()
    repo.recent_authors.return_value = [author_id] * 11 + [999]
    channel = _patched_channel()
    task = ManagerTask()
    bot = _stub_get_channel(channel)

    with patch('nova_core.ccboard.manager._get_entry_repo', return_value=repo), patch('nova_core.client.core.bot', bot):
        await task._announce_sweep(entry, cfg, channel)

    channel.send.assert_awaited_once()


@pytest.mark.asyncio
async def test_sweep_at_4_does_not_send():
    """streak of 4 (not 3/5/11) -> no announcement"""
    entry = _make_entry()
    cfg = _make_cfg()
    repo = _patched_repo()
    repo.recent_authors.return_value = [author_id, author_id, author_id, author_id, 999]
    channel = _patched_channel()
    task = ManagerTask()
    bot = _stub_get_channel(channel)

    with patch('nova_core.ccboard.manager._get_entry_repo', return_value=repo), patch('nova_core.client.core.bot', bot):
        await task._announce_sweep(entry, cfg, channel)

    channel.send.assert_not_called()


@pytest.mark.asyncio
async def test_sweep_streak_interrupted_no_announcement():
    """another author appears mid-streak -> streak resets, no announcement"""
    entry = _make_entry()
    cfg = _make_cfg()
    repo = _patched_repo()
    # newest first: self, self, OTHER -> streak only counts the leading run -> 2
    repo.recent_authors.return_value = [author_id, author_id, 999, author_id, author_id, author_id]
    channel = _patched_channel()
    task = ManagerTask()
    bot = _stub_get_channel(channel)

    with patch('nova_core.ccboard.manager._get_entry_repo', return_value=repo), patch('nova_core.client.core.bot', bot):
        await task._announce_sweep(entry, cfg, channel)

    channel.send.assert_not_called()


@pytest.mark.asyncio
async def test_sweep_swallows_exceptions():
    """recent_authors raises -> no propagation, no send"""
    entry = _make_entry()
    cfg = _make_cfg()
    repo = _patched_repo()
    repo.recent_authors.side_effect = RuntimeError('db down')
    channel = _patched_channel()
    task = ManagerTask()
    bot = _stub_get_channel(channel)

    with patch('nova_core.ccboard.manager._get_entry_repo', return_value=repo), patch('nova_core.client.core.bot', bot):
        await task._announce_sweep(entry, cfg, channel)

    channel.send.assert_not_called()


# --- registration test ---
# mock-compensation: register_bot_tasks is mocked in other tests by replacing the scheduler;
# this real-call test verifies the manager singleton is wired into the task list.


def test_manifest_tasks_includes_manager():
    """ccboard manager is now registered via FeatureManifest.tasks, not register_bot_tasks."""
    import nova_core.ccboard as ccboard_mod
    from nova_core.ccboard.manager import manager_task as ccboard_manager_task

    assert ccboard_manager_task in ccboard_mod.manifest.tasks


def test_register_bot_tasks_idempotent():
    """calling twice doesn't re-register the manager"""
    from nova_core.ccboard.manager import manager_task as ccboard_manager_task
    from nova_core.tasks import register_bot_tasks

    scheduler = MagicMock()
    scheduler.registered_tasks = MagicMock(return_value=[ccboard_manager_task])
    scheduler.register = MagicMock()

    register_bot_tasks(scheduler)

    registered = [call.args[0] for call in scheduler.register.call_args_list]
    assert ccboard_manager_task not in registered


@pytest.mark.asyncio
async def test_standalone_bot_cannot_announce_sweep():
    entry = _make_entry()
    entry.snapshot.author.bot = True
    repo = _patched_repo()
    channel = _patched_channel()
    with patch('nova_core.ccboard.manager._get_entry_repo', return_value=repo):
        await ManagerTask()._announce_sweep(entry, _make_cfg(), channel)
    repo.recent_authors.assert_not_awaited()
    channel.send.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('positive', 'net', 'negative_threshold', 'qualifies'),
    [
        (6, 4, -6, True),
        (5, 5, -6, False),
        (0, -6, -6, True),
        (0, -8, -6, True),
        (2, -4, -6, True),
        (6, 0, -6, True),
        (5, 1, -6, False),
        (2, -2, -6, False),
        (0, -6, None, False),
    ],
)
async def test_signed_post_thresholds(positive, net, negative_threshold, qualifies):
    cfg = _make_cfg(threshold=6, negative_threshold=negative_threshold, points_label='points')
    entry = _make_entry(positive_points=positive, net_points=net)
    channel = _patched_channel()
    channel.send.return_value = MagicMock(id=new_post_id, add_reaction=AsyncMock())
    repo = _patched_repo()
    with patch('nova_core.ccboard.manager._get_entry_repo', return_value=repo), patch('nova_core.client.core.bot', _stub_get_channel(channel)):
        await ManagerTask()._sync_post(entry, cfg)
    if qualifies:
        channel.send.assert_awaited_once()
        assert channel.send.await_args.kwargs['content'].startswith(f'**{net} points** | ')
        repo.set_starboard_message.assert_awaited_once_with(message_id, new_post_id)
    else:
        channel.send.assert_not_awaited()
        repo.set_starboard_message.assert_not_awaited()


async def test_linked_sweep_mentions_primary_and_keeps_posting_author():
    entry = _make_entry()
    cfg = _make_cfg(account_links={str(author_id): '999'})
    repo = _patched_repo()
    repo.recent_authors.return_value = [author_id, 999, author_id, None, author_id]
    channel = _patched_channel()
    with patch('nova_core.ccboard.manager._get_entry_repo', return_value=repo):
        await ManagerTask()._announce_sweep(entry, cfg, channel)
    assert '<@999>' in channel.send.await_args.kwargs['embed'].description
    assert entry.snapshot.author.id == author_id


@pytest.mark.asyncio
async def test_sweep_uses_escaped_display_name_of_primary():
    entry = _make_entry()
    cfg = _make_cfg(account_links={str(author_id): '999'}, display_names={str(author_id): 'Alternate', '999': 'Old_Name @everyone'})
    repo = _patched_repo()
    repo.recent_authors.return_value = [author_id, 999, author_id]
    channel = _patched_channel()
    with patch('nova_core.ccboard.manager._get_entry_repo', return_value=repo):
        await ManagerTask()._announce_sweep(entry, cfg, channel)
    description = channel.send.await_args.kwargs['embed'].description
    assert r'Old\_Name' in description
    assert '@everyone' not in description
    assert 'Alternate' not in description


@pytest.fixture
def video_post():
    entry = _make_entry()
    item = {'filename': 'SPOILER_clip.mp4', 'size': 4, 'content_type': 'video/mp4', 'url': 'https://cdn.discordapp.com/attachments/1/42/clip.mp4?expired'}
    entry.snapshot.content = MessageContent(text='', attachments=[item])
    board = _patched_channel()
    board.guild.id = guild_id
    board.guild.filesize_limit = 1024
    source = board.guild.get_channel_or_thread.return_value
    state = MagicMock(allowed_mentions=None)
    state.http.get_from_cdn = AsyncMock(return_value=b'clip')
    attachment = discord.Attachment(state=state, data=dict(item, id='42', url=item['url'].replace('expired', 'fresh')))
    source.fetch_message = AsyncMock(return_value=MagicMock(attachments=[attachment]))
    board.send.return_value.id = new_post_id
    return entry, board, state, source


async def test_video_post_refreshes_url_and_preserves_spoiler(video_post):
    entry, board, state, source = video_post
    with patch('nova_core.ccboard.manager._get_entry_repo', return_value=_patched_repo()), patch('nova_core.client.core.bot', _stub_get_channel(board)):
        await ManagerTask()._sync_post(entry, _make_cfg(emojis={}))
    source.fetch_message.assert_awaited_once_with(message_id)
    state.http.get_from_cdn.assert_awaited_once_with('https://cdn.discordapp.com/attachments/1/42/clip.mp4?fresh')
    board.send.assert_awaited_once()
    payload = board.send.await_args.kwargs
    assert 'embeds' not in payload
    assert 'content' not in payload
    header, card, gallery = payload['view'].to_components()
    assert str(message_id) in header['content']
    assert '*sent a video*' in card['components'][0]['content']
    assert gallery['items'][0]['media']['url'] == 'attachment://SPOILER_clip.mp4'
    assert gallery['items'][0]['spoiler']
    assert payload['files'][0].spoiler
    assert payload['files'][0].fp.read() == b'clip'
    assert payload['allowed_mentions'].to_dict()['parse'] == []


async def test_video_edit_preserves_old_files_and_skips_duplicate_uploads(video_post):
    """exercise real pycord multipart serialization since a mocked edit also accepts files on partial messages."""
    import json

    from discord.http import HTTPClient

    from nova_core.ccboard.delivery import edit_post

    entry, board, state, source = video_post
    board.id = ccboard_channel_id
    old = {'id': '29', 'filename': 'other.txt', 'size': 3, 'url': 'https://example.org/other.txt', 'proxy_url': 'https://example.org/other.txt'}
    data = {'id': str(post_id), 'attachments': [old], 'embeds': [], 'edited_timestamp': None, 'type': 0, 'pinned': False, 'mention_everyone': False, 'tts': False, 'content': ''}
    http = HTTPClient.__new__(HTTPClient)
    http.request = AsyncMock(return_value=data)
    state.http = http
    board.fetch_message = AsyncMock(return_value=discord.Message(state=state, channel=board, data=data))
    await edit_post(entry, _make_cfg(), board, post_id)
    form = http.request.await_args.kwargs['form']
    payload = json.loads(form[0]['value'])
    assert [str(a['id']) for a in payload['attachments']] == ['29', '0']
    assert form[1]['filename'] == 'SPOILER_clip.mp4'
    assert payload['flags'] & 32768
    assert not payload['embeds']
    assert payload['content'] is None
    assert '*sent a video*' in payload['components'][1]['components'][0]['content']

    uploaded = dict(old, id='99', filename='SPOILER_clip.mp4', size=4)
    board.fetch_message.return_value = discord.Message(state=state, channel=board, data=dict(data, attachments=[old, uploaded]))
    await edit_post(entry, _make_cfg(), board, post_id)
    source.fetch_message.assert_awaited_once()
    assert 'files' not in http.request.await_args.kwargs
    assert 'attachments' not in http.request.await_args.kwargs['json']
    assert http.request.await_args.kwargs['json']['components'] == payload['components']


@pytest.mark.parametrize('problem', ['oversize', 'missing', 'replaced', 'download', 'upload'])
async def test_unavailable_video_keeps_the_board_post(video_post, problem):
    from nova_core.ccboard.delivery import edit_post

    entry, board, state, source = video_post
    post = MagicMock(attachments=[], edit=AsyncMock())
    board.fetch_message = AsyncMock(return_value=post)
    if problem == 'oversize':
        board.guild.filesize_limit = 3
    elif problem == 'missing':
        source.fetch_message.side_effect = discord.NotFound(MagicMock(status=404), 'missing')
    elif problem == 'replaced':
        source.fetch_message.return_value.attachments[0].id = 43
    elif problem == 'download':
        state.http.get_from_cdn.side_effect = TimeoutError
    else:
        post.edit.side_effect = [discord.HTTPException(MagicMock(status=413), 'too large'), None]
    await edit_post(entry, _make_cfg(), board, post_id)
    assert post.edit.await_count == (2 if problem == 'upload' else 1)
    payload = post.edit.await_args.kwargs
    assert 'files' not in payload
    assert payload['embeds'][0].description == '*sent a video*'
    assert str(message_id) in payload['content']
    board.send.assert_not_called()


@pytest.mark.parametrize('provider', ['tenor', 'klipy'])
async def test_animation_upload_and_repeat_edit(video_post, respx_mock, provider):
    import httpx

    from nova_core.ccboard.delivery import edit_post

    entry, board, _, source = video_post
    link = f'https://{provider}.com/' + ('view/cat-gif-123' if provider == 'tenor' else 'gifs/cat')
    host = 'media.tenor.com' if provider == 'tenor' else 'static.klipy.com'
    video = f'https://{host}/example/cat.mp4'
    stored = {'url': link, 'thumbnail_url': f'https://{host}/example/cat.png'}
    if provider == 'tenor':
        source.fetch_message.return_value.embeds = [discord.Embed.from_dict({'type': 'gifv', 'url': link, 'video': {'url': video}})]
    else:
        stored['video_url'] = video
    entry.snapshot.content = MessageContent(text=link, embeds=[stored])
    original = entry.snapshot.model_dump()
    data = b'\x00\x00\x00\x10ftypisom0000'
    route = respx_mock.get(video).mock(return_value=httpx.Response(200, content=data))
    filename = f'ccboard-{message_id}.mp4'

    async def capture(**kwargs):
        (embed,) = kwargs['embeds']
        assert embed.description == link
        assert 'image' not in embed.to_dict()
        if 'files' in kwargs:
            (file,) = kwargs['files']
            assert file.filename == filename
            assert file.fp.read() == data

    post = MagicMock(attachments=[], edit=AsyncMock(side_effect=capture))
    board.fetch_message = AsyncMock(return_value=post)
    await edit_post(entry, _make_cfg(), board, post_id)
    assert 'files' in post.edit.await_args.kwargs
    post.attachments = [MagicMock(filename=filename)]
    await edit_post(entry, _make_cfg(), board, post_id)
    assert 'files' not in post.edit.await_args.kwargs
    assert route.call_count == 1
    assert 'authorization' not in route.calls[0].request.headers
    assert source.fetch_message.await_count == int(provider == 'tenor')
    assert entry.snapshot.model_dump() == original


@pytest.mark.parametrize('failure', ['changed_link', 'redirect', 'untrusted', 'oversize', 'invalid', 'timeout', 'missing'])
async def test_animation_falls_back_to_thumbnail(video_post, respx_mock, failure):
    import httpx

    from nova_core.ccboard.delivery import deliver

    entry, board, _, source = video_post
    link = 'https://tenor.com/view/cat-gif-123'
    thumbnail = 'https://media.tenor.com/example/cat.png'
    video = 'https://media.tenor.com/example/cat.mp4'
    stored = {'url': link, 'thumbnail_url': thumbnail, 'video_url': video}
    if failure == 'untrusted':
        stored['video_url'] = 'https://media.tenor.com.example.org/example/cat.mp4'
    elif failure == 'changed_link':
        del stored['video_url']
        source.fetch_message.return_value.embeds = [discord.Embed.from_dict({'type': 'gifv', 'url': link + '4', 'video': {'url': video}})]
    elif failure == 'missing':
        del stored['video_url']
        source.fetch_message.side_effect = discord.NotFound(MagicMock(status=404), 'missing')
    elif failure == 'redirect':
        respx_mock.get(video).mock(return_value=httpx.Response(302, headers={'Location': 'https://example.org/video.mp4'}))
    elif failure == 'oversize':
        respx_mock.get(video).mock(return_value=httpx.Response(200, content=b'0000ftyp' + bytes(board.guild.filesize_limit)))
    elif failure == 'timeout':
        respx_mock.get(video).mock(side_effect=httpx.ReadTimeout('timed out'))
    else:
        respx_mock.get(video).mock(return_value=httpx.Response(200, content=b'not a video'))
    entry.snapshot.content = MessageContent(text=link, embeds=[stored])
    await deliver(entry, _make_cfg(), board.guild, board.send)
    board.send.assert_awaited_once()
    assert 'files' not in board.send.await_args.kwargs
    (embed,) = board.send.await_args.kwargs['embeds']
    assert embed.image.url == thumbnail
    assert embed.description == link


async def test_link_only_snapshot_recovers_still_when_video_is_unavailable(video_post, respx_mock):
    from nova_core.ccboard.delivery import deliver, has_video

    entry, board, _, source = video_post
    link = 'https://tenor.com/view/cat-gif-123'
    thumbnail = 'https://media.tenor.com/example/cat.png'
    entry.snapshot.content = MessageContent(text=link)
    source.fetch_message.return_value.embeds = [discord.Embed.from_dict({'type': 'gifv', 'url': link, 'thumbnail': {'url': thumbnail}})]
    assert has_video(entry)
    await deliver(entry, _make_cfg(), board.guild, board.send)
    assert not respx_mock.calls
    assert not entry.snapshot.content.embeds
    assert board.send.await_args.kwargs['embeds'][0].image.url == thumbnail


def test_shared_leaderboard_credit_is_per_person_and_bot_specific():
    from nova_core.ccboard.repositories import leaderboard_recipients

    cfg = _make_cfg(shared_credit_bots=['101'], account_links={'102': '101', '201': '202'})
    assert leaderboard_recipients(cfg, 101, is_bot=True, effective_author_id=201) == {101, 202}
    assert leaderboard_recipients(cfg, 101, is_bot=True, effective_author_id=102) == {101}
    assert leaderboard_recipients(cfg, 101, is_bot=True, effective_author_id=None) == {101}
    assert leaderboard_recipients(cfg, 103, is_bot=True, effective_author_id=None) == set()
    assert leaderboard_recipients(cfg, 103, is_bot=True, effective_author_id=201) == {202}
    assert leaderboard_recipients(cfg, 101, is_bot=False, effective_author_id=201) == {202}
    assert cfg.counted_votes({101: 5, 201: 2}, 201) == {101: 5}


async def test_manager_suppresses_previously_queued_nested_post(monkeypatch):
    from nova_core import ccboard

    entry = _make_entry()
    entry.snapshot.author.bot = True
    repo = _patched_repo()
    repo.get_by_starboard_message = AsyncMock(return_value=_make_entry(starboard_message_id=message_id))
    monkeypatch.setattr(ccboard, '_entry_repo', repo)
    task = ManagerTask()
    with patch.object(task, '_create_post') as create:
        await task._sync_post(entry, _make_cfg())
        create.assert_not_awaited()
    repo.get_by_starboard_message.assert_awaited_once_with(message_id)


@freeze_time('2026-12-25 12:00:00')
async def test_manager_rechecks_queue_state_under_lock(guild, public_channels, monkeypatch):
    """ignore stale candidates even when the selection query saw them as eligible."""
    from nova_core.ccboard import manager

    guild.ccboard = _make_cfg()
    repo = _patched_repo()
    repo.find_settled.side_effect = [[_make_entry() for _ in range(4)], []]
    synced = _make_entry()
    synced.is_dirty = False
    linked = _make_entry(starboard_message_id=post_id)
    linked.is_dirty = True
    recent = _make_entry()
    recent.is_dirty = True
    recent.last_reaction_at = int(manager.time.time())
    repo.get = AsyncMock(side_effect=[None, synced, linked, recent])
    monkeypatch.setattr(manager, '_get_entry_repo', lambda: repo)
    task = ManagerTask()
    task._applied_links[guild_id] = {}
    sync = AsyncMock()
    monkeypatch.setattr(task, '_sync_post', sync)
    await task.run()
    assert [call.kwargs['posted'] for call in repo.find_settled.await_args_list] == [False, True]
    assert repo.get.await_count == 4
    sync.assert_not_awaited()
    repo.mark_synced.assert_not_awaited()


async def test_video_score_header_survives_component_serialization(video_post, monkeypatch):
    from nova_core.ccboard.delivery import deliver
    from nova_core.ccboard.watcher import board_header_target
    from nova_core.client import messages

    entry, board, _, _ = video_post
    entry.snapshot.content.text = 'original caption'
    await deliver(entry, _make_cfg(), board.guild, board.send)
    header, card, gallery = board.send.await_args.kwargs['view'].to_components()
    assert 'original caption' in card['components'][0]['content']
    assert gallery['type'] == 12
    author = MagicMock(id=99)
    monkeypatch.setattr(messages, 'bot', MagicMock(user=author))
    post = MagicMock(author=author, content='', components=[discord.components.TextDisplay(header)])
    assert board_header_target(messages.message_header(post), entry.guild_id, author.id, author.id) == (entry.channel_id, entry.message_id)
    post.author = MagicMock(id=100)
    assert messages.message_header(post) == ''


async def test_video_card_without_remaining_files_keeps_component_layout(video_post):
    from nova_core.ccboard.delivery import edit_post

    entry, board, _, _ = video_post
    entry.snapshot.content.text = 'a' * 4000
    board.guild.filesize_limit = 1
    post = MagicMock(attachments=[], edit=AsyncMock(), flags=discord.MessageFlags(is_components_v2=True))
    board.fetch_message = AsyncMock(return_value=post)
    await edit_post(entry, _make_cfg(), board, post_id)
    header, card = post.edit.await_args.kwargs['view'].to_components()
    assert len(header['content']) + len(card['components'][0]['content']) <= 4000
