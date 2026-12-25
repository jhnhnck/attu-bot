# SPDX-License-Identifier: Apache-2.0
"""tests.python.unit.test_nova_admin | _AdminSession state transitions and slug resolution."""

import json
import os
import time as _time


os.environ['TZ'] = 'UTC'
_time.tzset()

from unittest.mock import MagicMock

import pytest
from nova_admin import AdminCmd, _AdminSession


pytestmark = pytest.mark.unit


# --- helpers ---


def _resp(data, status=200):
    """build a mock httpx response with is_success, status_code, and json()."""
    r = MagicMock()
    r.is_success = status < 300
    r.status_code = status
    r.json.return_value = data
    r.text = repr(data)
    return r


def _session():
    """create a fresh _AdminSession with test credentials."""
    return _AdminSession(api_key='test-key', server_url='http://localhost:8000')


@pytest.mark.parametrize('args', ['{link} --json', '--json {link}'])
def test_inspect_message_json_preserves_full_response(args, capsys):
    client = MagicMock()
    data = {
        'id': '123456789012345678',
        'author': {'name': 'author', 'id': '42'},
        'channel_id': '22',
        'content': 'a' * 250 + '\n⭐',
        'embeds': [{'description': 'full preview'}],
        'attachments': [{'filename': 'clip.mp4', 'url': 'https://example.org/clip.mp4'}],
        'pinned': False,
        'edited_at': None,
    }
    client.request.return_value = _resp(data)
    link = f'https://discord.com/channels/11/22/{data["id"]}'
    AdminCmd(_session(), client).onecmd('inspect message ' + args.format(link=link))
    output = capsys.readouterr().out
    assert json.loads(output) == data
    assert '⭐' in output
    assert client.request.call_args.kwargs['params'] == {'guild_id': 11, 'channel_id': 22, 'message_id': int(data['id'])}


def test_inspect_message_defaults_to_summary(capsys):
    client = MagicMock()
    client.request.return_value = _resp({'id': '33', 'channel_id': '22', 'author': {'name': 'author', 'id': '42'}, 'content': 'a' * 200 + 'hidden', 'embeds': [{'title': 'hidden'}]})
    AdminCmd(_session(), client).onecmd('inspect message https://discord.com/channels/11/22/33')
    output = capsys.readouterr().out
    assert 'embeds:   1' in output
    assert 'a' * 200 + '...' in output
    assert 'hidden' not in output


@pytest.mark.parametrize('args', ['--json', '--json --json', 'https://discord.com/channels/11/22/33 --unknown'])
def test_inspect_message_bad_flags_do_not_send_request(args, capsys):
    client = MagicMock()
    AdminCmd(_session(), client).onecmd(f'inspect message {args}')
    client.request.assert_not_called()
    assert 'usage: inspect message' in capsys.readouterr().out


# --- get_guilds ---


def test_get_guilds_returns_list():
    session = _session()
    guilds = [{'id': '111', 'name': 'Test Guild', 'slug': 'test-guild', 'role': 'primary'}]
    client = MagicMock()
    client.request.return_value = _resp(guilds)

    result = session.get_guilds(client)

    assert result == guilds


def test_get_guilds_on_error_returns_empty():
    session = _session()
    client = MagicMock()
    client.request.return_value = _resp({'detail': 'unauthorized'}, status=401)

    result = session.get_guilds(client)

    assert result == []


# --- ping ---


def test_ping_success():
    session = _session()
    client = MagicMock()
    client.request.return_value = _resp({'ok': True})

    result = session.ping(client)

    assert result is True


def test_ping_failure(capsys):
    session = _session()
    client = MagicMock()
    client.request.return_value = _resp({'detail': 'unauthorized'}, status=401)

    result = session.ping(client)

    assert result is False
    out = capsys.readouterr().out
    assert 'error 401' in out


# --- select_guild ---


def test_select_guild_success():
    session = _session()
    guilds = [{'id': '111', 'name': 'Test Guild', 'slug': 'test-guild', 'role': 'primary'}]
    channels = [{'id': '111001', 'name': 'general', 'slug': 'general', 'type': 'text_channel'}]
    roles = [{'id': '111010', 'name': 'Admin', 'slug': 'admin'}]

    def _side(method, url, **kwargs):
        if url.endswith('/api/admin/guilds'):
            return _resp(guilds)
        if url.endswith('/channels'):
            return _resp(channels)
        if url.endswith('/roles'):
            return _resp(roles)
        raise AssertionError(f'unexpected url: {url}')

    client = MagicMock()
    client.request.side_effect = _side

    result = session.select_guild(client, 'test-guild')

    assert result is True
    assert session.current_guild == guilds[0]
    assert session.channels == channels
    assert session.roles == roles


def test_select_guild_unknown_slug(capsys):
    session = _session()
    guilds = [{'id': '111', 'name': 'Test Guild', 'slug': 'test-guild', 'role': 'primary'}]
    client = MagicMock()
    client.request.return_value = _resp(guilds)

    result = session.select_guild(client, 'no-such-guild')

    assert result is False
    assert session.current_guild is None
    out = capsys.readouterr().out
    assert 'guild not found' in out
    assert 'no-such-guild' in out


def test_select_guild_channels_error_returns_false():
    session = _session()
    guilds = [{'id': '111', 'name': 'Test Guild', 'slug': 'test-guild', 'role': 'primary'}]

    def _side(method, url, **kwargs):
        if url.endswith('/api/admin/guilds'):
            return _resp(guilds)
        if url.endswith('/channels'):
            return _resp({'detail': 'not found'}, status=404)
        raise AssertionError(f'unexpected url: {url}')

    client = MagicMock()
    client.request.side_effect = _side

    result = session.select_guild(client, 'test-guild')

    assert result is False
    assert session.current_guild is None


def test_select_guild_sets_all_state():
    """select_guild populates current_guild, channels, and roles atomically on success."""
    session = _session()
    guilds = [
        {'id': '111', 'name': 'Test Guild', 'slug': 'test-guild', 'role': 'primary'},
        {'id': '222', 'name': 'Other Guild', 'slug': 'other-guild', 'role': 'secondary'},
    ]
    channels = [
        {'id': '111001', 'name': 'general', 'slug': 'general', 'type': 'text_channel'},
        {'id': '111002', 'name': 'announcements', 'slug': 'announcements', 'type': 'text_channel'},
    ]
    roles = [
        {'id': '111010', 'name': 'Admin', 'slug': 'admin'},
        {'id': '111011', 'name': 'Member', 'slug': 'member'},
    ]

    def _side(method, url, **kwargs):
        if url.endswith('/api/admin/guilds'):
            return _resp(guilds)
        if url.endswith('/channels'):
            return _resp(channels)
        if url.endswith('/roles'):
            return _resp(roles)
        raise AssertionError(f'unexpected url: {url}')

    client = MagicMock()
    client.request.side_effect = _side

    result = session.select_guild(client, 'other-guild')

    assert result is True
    assert session.current_guild == guilds[1]
    assert session.channels == channels
    assert session.roles == roles


# --- refresh ---


def test_refresh_updates_state():
    session = _session()
    session.current_guild = {'id': '111', 'name': 'Test Guild', 'slug': 'test-guild', 'role': 'primary'}
    session.channels = [{'id': '111001', 'name': 'general', 'slug': 'general', 'type': 'text_channel'}]
    session.roles = [{'id': '111010', 'name': 'Admin', 'slug': 'admin'}]

    new_channels = [
        {'id': '111001', 'name': 'general', 'slug': 'general', 'type': 'text_channel'},
        {'id': '111002', 'name': 'off-topic', 'slug': 'off-topic', 'type': 'text_channel'},
    ]
    new_roles = [
        {'id': '111010', 'name': 'Admin', 'slug': 'admin'},
        {'id': '111011', 'name': 'Member', 'slug': 'member'},
    ]

    def _side(method, url, **kwargs):
        if url.endswith('/channels'):
            return _resp(new_channels)
        if url.endswith('/roles'):
            return _resp(new_roles)
        raise AssertionError(f'unexpected url: {url}')

    client = MagicMock()
    client.request.side_effect = _side

    result = session.refresh(client)

    assert result is True
    assert session.channels == new_channels
    assert session.roles == new_roles


def test_refresh_no_guild_selected(capsys):
    session = _session()
    client = MagicMock()

    result = session.refresh(client)

    assert result is False
    client.request.assert_not_called()
    out = capsys.readouterr().out
    assert 'no guild selected' in out


def test_refresh_preserves_current_guild():
    """refresh replaces channels/roles but does not modify current_guild."""
    session = _session()
    original_guild = {'id': '111', 'name': 'Test Guild', 'slug': 'test-guild', 'role': 'primary'}
    session.current_guild = original_guild
    session.channels = []
    session.roles = []

    def _side(method, url, **kwargs):
        if url.endswith('/channels'):
            return _resp([{'id': '111001', 'name': 'general', 'slug': 'general', 'type': 'text_channel'}])
        if url.endswith('/roles'):
            return _resp([])
        raise AssertionError(f'unexpected url: {url}')

    client = MagicMock()
    client.request.side_effect = _side

    session.refresh(client)

    assert session.current_guild == original_guild


# --- resolve_channel_slug ---


def test_resolve_channel_slug_found():
    session = _session()
    session.channels = [
        {'id': '111001', 'name': 'general', 'slug': 'general', 'type': 'text_channel'},
        {'id': '111002', 'name': 'announcements', 'slug': 'announcements', 'type': 'text_channel'},
    ]
    result = session.resolve_channel_slug('general')
    assert result == session.channels[0]


def test_resolve_channel_slug_not_found():
    session = _session()
    session.channels = [{'id': '111001', 'name': 'general', 'slug': 'general', 'type': 'text_channel'}]
    result = session.resolve_channel_slug('no-such-channel')
    assert result is None


def test_resolve_channel_slug_empty_cache():
    session = _session()
    result = session.resolve_channel_slug('general')
    assert result is None


# --- resolve_role_slug ---


def test_resolve_role_slug_found():
    session = _session()
    session.roles = [
        {'id': '111010', 'name': 'Admin', 'slug': 'admin'},
        {'id': '111011', 'name': 'Member', 'slug': 'member'},
    ]
    result = session.resolve_role_slug('member')
    assert result == session.roles[1]


def test_resolve_role_slug_not_found():
    session = _session()
    session.roles = [{'id': '111010', 'name': 'Admin', 'slug': 'admin'}]
    result = session.resolve_role_slug('no-such-role')
    assert result is None


def test_resolve_role_slug_empty_cache():
    session = _session()
    result = session.resolve_role_slug('admin')
    assert result is None


# --- require_guild ---


def test_require_guild_false_when_none(capsys):
    session = _session()
    result = session.require_guild()
    assert result is False
    out = capsys.readouterr().out
    assert 'no guild selected' in out


def test_require_guild_true_when_set():
    session = _session()
    session.current_guild = {'id': '111', 'name': 'Test Guild', 'slug': 'test-guild', 'role': 'primary'}
    result = session.require_guild()
    assert result is True


@pytest.mark.parametrize('operation', ['convert', 'recover'])
@pytest.mark.parametrize(('args', 'dry_run'), [('', True), (' --confirm', False)])
def test_ccboard_explicit_confirmation(operation, args, dry_run):
    from nova_admin import AdminCmd

    session = _session()
    client = MagicMock()
    client.request.return_value = _resp({'summary': 'done', 'stats': {'entries_processed': 2}})
    shell = AdminCmd(session, client)
    shell.do_ccboard(operation + args)
    session.current_guild = {'slug': 'example'}
    shell.do_ccboard(operation + ' --confirm extra')
    client.request.assert_not_called()
    shell.do_ccboard(operation + args)
    assert client.request.call_args.args == ('POST', f'http://localhost:8000/api/admin/ops/example/ccboard/{operation}')
    assert client.request.call_args.kwargs['json'] == {'dry_run': dry_run, 'resume': False}


@pytest.mark.parametrize(('command', 'operation'), [('convert --confirm --resume', 'convert'), ('regen --linked-only --resume', 'regen-linked'), ('status', 'status')])
def test_board_progress(command, operation, capsys):
    from nova_admin import AdminCmd

    session = _session()
    session.current_guild = {'slug': 'example'}
    client = MagicMock()
    client.request.return_value = _resp({'state': 'running', 'operation': 'linked', 'completed': 20, 'total': 123, 'stats': {'edited': 19}})
    shell = AdminCmd(session, client)
    for invalid in ('regen --resume', 'regen --linked', 'convert --resume', 'status --confirm'):
        shell.do_ccboard(invalid)
    client.request.assert_not_called()
    capsys.readouterr()
    shell.do_ccboard(command)
    assert client.request.call_args.args[1].endswith(f'/ccboard/{operation}')
    assert client.request.call_args.kwargs['json']['resume'] == (operation != 'status')
    assert capsys.readouterr().out.splitlines() == ['linked running - 20/123 processed', 'edited = 19']


def test_guild_use_no_cache_can_read_epoch_without_channel_or_role_access(capsys):
    session = _session()
    session.current_guild = {'slug': 'old'}
    session.channels = [{'name': 'old-channel'}]
    session.roles = [{'name': 'old-role'}]
    client = MagicMock()
    client.request.side_effect = [
        _resp([{'slug': 'test-guild', 'id': '111', 'name': 'Test Guild'}]),
        _resp({'time': 100, 'year': 42, 'length': 14, 'paused': False, 'rollover_minutes': 1020}),
    ]
    cli = AdminCmd(session, client)
    cli.onecmd('guild use test-guild --no-cache')
    cli.onecmd('info epoch')
    assert session.guild_slug() == 'test-guild'
    assert session.channels == session.roles == []
    assert [call.args[1] for call in client.request.call_args_list] == [
        f'{session.server_url}/api/admin/guilds',
        f'{session.server_url}/api/admin/ops/test-guild/info/epoch',
    ]
    assert '42 PC' in capsys.readouterr().out


@pytest.mark.parametrize('resource', ['channels', 'roles'])
def test_guild_use_reports_failing_endpoint(resource, capsys):
    session = _session()
    client = MagicMock()
    responses = [_resp([{'slug': 'test-guild', 'id': '111', 'name': 'Test Guild'}])]
    if resource == 'roles':
        responses.append(_resp([]))
    client.request.side_effect = [*responses, _resp({'detail': 'private error'}, status=500)]
    AdminCmd(session, client).onecmd('guild use test-guild')
    out = capsys.readouterr().out
    assert f'error 500 on GET /api/admin/guilds/test-guild/{resource}' in out
    assert 'private error' not in out
    assert session.current_guild is None


@pytest.mark.parametrize('args', ['', '--no-cache', 'test-guild --other'])
def test_guild_use_rejects_invalid_options(args, capsys):
    client = MagicMock()
    AdminCmd(_session(), client).onecmd(f'guild use {args}')
    client.request.assert_not_called()
    assert 'usage: guild use' in capsys.readouterr().out


@pytest.mark.skipif(os.name != 'posix', reason='requires a Unix pseudo-terminal')
def test_prompt_word_and_character_erase():
    """exercise cmdloop in a real terminal because onecmd bypasses readline editing."""
    import select
    import subprocess
    import sys
    import termios
    from pathlib import Path

    import nova_admin

    program = """
from nova_admin import AdminCmd
class Capture(AdminCmd):
    def onecmd(self, line):
        print('received', repr(line), flush=True)
        return line == 'exit'
Capture(None, None).cmdloop()
"""
    master, slave = os.openpty()

    def read_prompt():
        data = b''
        while not data.endswith(b'nova-admin> '):
            assert select.select([master], [], [], 2)[0], data
            data += os.read(master, 4096)
        return data

    try:
        attrs = termios.tcgetattr(slave)
        attrs[6][termios.VERASE] = b'\x7f'
        termios.tcsetattr(slave, termios.TCSANOW, attrs)
        env = dict(os.environ, TERM='xterm', INPUTRC=os.devnull, HOME='/nonexistent')
        with subprocess.Popen([sys.executable, '-c', program], cwd=Path(nova_admin.__file__).parent, env=env, stdin=slave, stdout=slave, stderr=slave) as process:  # noqa: S603 - fixed local interpreter and test program
            try:
                read_prompt()
                for key in (b'\x08', b'\x1b[127;5u', b'\x1b[8;5u', b'\x1b[27;5;127~', b'\x1b[27;5;8~', b'\x17'):
                    os.write(master, b'guild wrong' + key + b'list\n')
                    assert b"received 'guild list'" in read_prompt()
                os.write(master, b'guild listt\x7f\n')
                assert b"received 'guild list'" in read_prompt()
                os.write(master, b'exit\n')
                assert process.wait(timeout=2) == 0
            finally:
                if process.poll() is None:
                    process.kill()
    finally:
        os.close(master)
        os.close(slave)


def test_interrupt_during_command_keeps_prompt_and_never_replays(capsys):
    client = MagicMock()
    client.request.side_effect = KeyboardInterrupt()
    session = _session()
    session.current_guild = {'slug': 'test-guild'}
    cli = AdminCmd(session, client)
    assert not cli.onecmd('config set epoch.year 42')
    assert not cli.onecmd('')
    client.request.assert_called_once()
    assert 'check server state' in capsys.readouterr().out
    assert session.guild_slug() == 'test-guild'


@pytest.mark.parametrize('interrupt_at_ping', [False, True])
def test_interrupt_during_startup_or_prompt_exits_cleanly(monkeypatch, interrupt_at_ping):
    import nova_admin

    client = MagicMock()
    client.__enter__.return_value = client
    client.request.return_value = _resp({'ok': True})
    if interrupt_at_ping:
        client.request.side_effect = KeyboardInterrupt()
    monkeypatch.setattr('sys.argv', ['nova_admin'])
    monkeypatch.setenv('ATTU_ADMIN_KEY', 'test-key')
    monkeypatch.setattr(nova_admin.httpx, 'Client', lambda **kwargs: client)
    monkeypatch.setattr('builtins.input', MagicMock(side_effect=KeyboardInterrupt()))
    assert nova_admin.main() == 130
    client.__exit__.assert_called_once()


def test_guild_permissions_no_cache_and_preview(tmp_path, capsys):
    client = MagicMock()
    report = {'preview': True, 'ok': False, 'counts': {'missing': 1}, 'checks': [{'status': 'missing', 'feature': 'marker', 'target_id': '333', 'detail': 'grant send_messages'}]}
    client.request.side_effect = [_resp([{'id': '111', 'slug': 'test-guild', 'name': 'Test Guild'}]), _resp(report), _resp(report)]
    shell = AdminCmd(_session(), client)
    shell.onecmd('guild permissions')
    client.request.assert_not_called()
    shell.onecmd('guild use test-guild --no-cache')
    path = tmp_path / 'targets.json'
    shell.onecmd(f'guild permissions --preview {path}')
    assert client.request.call_count == 1
    preview = {'guild_id': '111', 'markers': ['333']}
    path.write_text(json.dumps({'guild_slug': 'other'}))
    shell.onecmd(f'guild permissions --preview {path}')
    assert client.request.call_count == 1
    path.write_text(json.dumps({'guild_slug': 'test-guild', 'markers': ['333']}))
    shell.onecmd(f'guild permissions --preview {path}')
    assert 'missing marker [333] grant send_messages' in capsys.readouterr().out
    shell.onecmd(f'guild permissions --json --preview {path}')
    assert json.loads(capsys.readouterr().out) == report
    assert client.request.call_args.kwargs['json'] == {'preview': preview}


def test_retention_inventory_requires_selection(capsys):
    client = MagicMock()
    report = {'guild_id': '111', 'messages_due': 5, 'log_receipts_due': 2}
    client.request.side_effect = [_resp([{'id': '111', 'slug': 'test-guild', 'name': 'Test Guild'}]), _resp(report)]
    shell = AdminCmd(_session(), client)
    shell.onecmd('guild retention')
    client.request.assert_not_called()
    shell.onecmd('guild use test-guild --no-cache')
    capsys.readouterr()
    shell.onecmd('guild retention')
    assert json.loads(capsys.readouterr().out) == report
    assert client.request.call_args.args[1].endswith('/api/admin/ops/test-guild/retention')


@pytest.mark.parametrize(('flags', 'preview'), [('--resume', True), ('--confirm --resume', False)])
def test_recovery_status_and_resume(flags, preview, capsys):
    session = _session()
    session.current_guild = {'slug': 'example'}
    client = MagicMock()
    client.request.return_value = _resp({'operation': 'recover', 'state': 'running', 'dry_run': preview, 'completed': 1, 'total': 5, 'stats': {'scanned': 257}})
    shell = AdminCmd(session, client)
    shell.do_ccboard(f'recover {flags}')
    assert client.request.call_args.kwargs['json'] == {'resume': True, 'dry_run': preview}
    shell.do_ccboard('status')
    mode = 'preview' if preview else 'apply'
    assert capsys.readouterr().out.splitlines() == [f'recover {mode} running - 1/5 channels', 'scanned = 257'] * 2


def test_permission_audit_not_ready(capsys):
    session = _session()
    session.current_guild = {'slug': 'test-guild', 'id': '111'}
    client = MagicMock()
    client.request.return_value = _resp({'detail': 'private'}, status=503)
    AdminCmd(session, client).onecmd('guild permissions --json')
    output = capsys.readouterr().out
    assert 'check bot startup and guild readiness' in output
    assert 'private' not in output


def test_duplicate_audit_is_read_only(capsys):
    session = _session()
    session.current_guild = {'slug': 'test-guild', 'id': '111'}
    client = MagicMock()
    shell = AdminCmd(session, client)
    report = {'duplicates': [{'original': 'original-url', 'source': 'source-url', 'post': None, 'votes': {'additional': {'123': 5}, 'overlap': 0, 'ignored': 0, 'conflicts': {}}}]}
    client.request.return_value = _resp(report)
    shell.onecmd('ccboard duplicates --confirm')
    client.request.assert_not_called()
    shell.onecmd('ccboard duplicates')
    assert '1 additional' in capsys.readouterr().out
    assert client.request.call_args.args == ('GET', 'http://localhost:8000/api/admin/ops/test-guild/ccboard/duplicates')
    shell.onecmd('ccboard duplicates --json')
    assert json.loads(capsys.readouterr().out) == report


def test_duplicate_removal_uses_single_guild_preview_once(capsys):
    session = _session()
    session.current_guild = {'slug': 'test-guild', 'id': '111'}
    client = MagicMock()
    shell = AdminCmd(session, client)
    preview = _resp({'duplicates': [], 'revision': 'a' * 64})
    client.request.side_effect = [preview, preview, _resp({'deleted': 18, 'unposted': 159, 'missing': 0, 'skipped': [{'source': '9', 'reason': 'unmatched live vote'}]})]
    shell.onecmd('ccboard duplicates --json')
    session.current_guild = {'slug': 'other', 'id': '222'}
    shell.onecmd('ccboard duplicates --confirm')
    assert client.request.call_count == 1
    shell.onecmd('ccboard duplicates')
    shell.onecmd('ccboard duplicates --confirm')
    assert client.request.call_args.args == ('POST', 'http://localhost:8000/api/admin/ops/other/ccboard/duplicates')
    assert client.request.call_args.kwargs['json'] == {'confirm': True, 'revision': 'a' * 64}
    output = capsys.readouterr().out
    assert 'deleted 18 posts' in output
    assert 'skipped source 9 - unmatched live vote' in output
    shell.onecmd('ccboard duplicates --confirm')
    assert client.request.call_count == 3


def test_profile_commands(capsys):
    session = _session()
    session.current_guild = {'slug': 'example'}
    client = MagicMock()
    shell = AdminCmd(session, client)
    data = {'selected': 'playground', 'profiles': {'playground': {'welcome': 'welcome {user}'}}, 'effective': {'welcome': 'hello {user}'}}
    client.request.return_value = _resp({'value': data})
    shell.onecmd('profile list')
    assert 'playground' in capsys.readouterr().out
    shell.onecmd('profile preview')
    assert json.loads(capsys.readouterr().out) == {'welcome': 'hello @Pat'}
    shell.onecmd('profile compare')
    assert json.loads(capsys.readouterr().out) == {'welcome': ['hello {user}', 'welcome {user}']}
    shell.onecmd('profile select playground')
    assert client.request.call_args.args[1].endswith('/config/profile')
    shell.onecmd('profile set welcome hello there {user}')
    assert client.request.call_args.kwargs['json'] == {'value': 'hello there {user}'}
    shell.onecmd('profile reset welcome')
    assert client.request.call_args.args[1].endswith('/config/messages.welcome')
    assert client.request.call_args.kwargs['json'] == {'value': None}


@pytest.mark.parametrize('failure', ['selection', 'preview', 'patch', 'readback', None])
def test_opening_stops_on_failure(failure, monkeypatch, capsys):
    from datetime import datetime
    from pathlib import Path
    from zoneinfo import ZoneInfo

    session = _session()
    session.current_guild = {'id': '111', 'slug': 'attu', 'role': 'primary'}
    targets = json.loads((Path(__file__).parents[2] / 'fixtures/playground-permissions.json').read_text())
    channels = [{'id': value, 'name': 'target'} for item in targets.values() for value in (item if isinstance(item, list) else [item])]

    def select(client, slug):
        assert slug == 'jhns-playground'
        if failure == 'selection':
            return False
        session.channels = channels
        session.current_guild = {'id': '222', 'slug': slug, 'role': 'secondary'}
        return True

    saved = {}
    writes = []

    def request(client, method, path, **kwargs):
        assert 'jhns-playground' in path
        if path.endswith('permissions'):
            return {'guild_id': '222', 'ok': failure != 'preview'}
        if path.endswith('/ops/jhns-playground/retention'):
            return {'guild_id': '222', 'log_channel': targets['logs']}
        if path.endswith('year-stats'):
            return {'era': 'AD', 'recorded_year': datetime.now(ZoneInfo('America/New_York')).year}
        key = path.split('/')[-1]
        if method == 'PATCH':
            writes.append(key)
            if failure == 'patch':
                return None
            saved[key] = kwargs['json']['value']
        return {'key': key, 'value': None if method == 'GET' and failure == 'readback' else saved[key]}

    monkeypatch.setattr(session, 'select_guild', select)
    monkeypatch.setattr(session, '_request', request)
    answers = iter(['222', '30/90'])
    monkeypatch.setattr('builtins.input', lambda _: next(answers))
    AdminCmd(session, MagicMock()).onecmd('playground open')
    if failure:
        assert writes == ([] if failure in ('selection', 'preview') else ['intake'])
        assert 'opening stopped' in capsys.readouterr().out
    else:
        assert writes[0] == writes[-1] == 'intake'
        assert saved['intake'] == {'enabled': True, 'excluded': targets['excluded']}
        assert saved['eggs'] is False
        assert saved['retention'] == '30/90'
        assert 'settings verified' in capsys.readouterr().out


def test_opening_lists_all_unresolved_targets_before_any_writes(capsys):
    from pathlib import Path

    targets = json.loads((Path(__file__).parents[2] / 'fixtures/playground-permissions.json').read_text())
    missing = {targets['excluded'][3], targets['excluded'][5], targets['bot_color']}
    ids = {value for item in targets.values() for value in (item if isinstance(item, list) else [item]) if isinstance(value, str)}
    channels = [{'id': value, 'name': 'target'} for value in ids - missing]
    client = MagicMock()
    client.request.side_effect = [_resp([{'id': '222', 'slug': targets['guild_slug'], 'role': 'secondary'}]), _resp(channels), _resp([])]
    AdminCmd(_session(), client).onecmd('playground open')
    output = capsys.readouterr().out
    for item in missing:
        assert f'[{item}]' in output
    assert 'before any settings were saved' in output
    assert 'settings verified' not in output
    assert 'guild permissions --preview' in output
    assert [call.args[0] for call in client.request.call_args_list] == ['GET'] * 3


def test_year_stats_uses_the_guild_era(capsys):
    session = _session()
    session.current_guild = {'id': '222', 'slug': 'jhns-playground', 'role': 'secondary'}
    client = MagicMock()
    client.request.return_value = _resp({'current_year': 2027, 'era': 'AD', 'epoch_year': 2027, 'elapsed_days': 0, 'epoch_time': 1798779600, 'year_span_duration': 365, 'year_span_start': 1798779600, 'year_span_end': 1830315600})
    AdminCmd(session, client).onecmd('info year-stats')
    output = capsys.readouterr().out
    assert output.count('2027 AD') == 2
    assert ' PC' not in output


def test_board_backlog(capsys):
    session = _session()
    client = MagicMock()
    shell = AdminCmd(session, client)
    shell.onecmd('ccboard backlog')
    session.current_guild = {'slug': 'test-guild', 'id': '111'}
    shell.onecmd('ccboard backlog --confirm')
    client.request.assert_not_called()
    capsys.readouterr()
    data = {
        'enabled': True,
        'intake': True,
        'total': 6324,
        'dirty': 4632,
        'waiting': 0,
        'settled': 4632,
        'edits': 3435,
        'unposted': 1197,
        'blocked_edits': 50,
        'blocked_unposted': 3,
        'qualifying': 15,
        'below_threshold': 1179,
    }
    client.request.return_value = _resp(data)
    shell.onecmd('ccboard backlog')
    assert client.request.call_args.args == ('GET', 'http://localhost:8000/api/admin/ops/test-guild/ccboard/backlog')
    output = capsys.readouterr().out
    assert '4,632 pending of 6,324' in output
    assert '15 qualifying, 1,179 below threshold, 3 blocked' in output
    assert '3,385 eligible, 50 blocked' in output
    shell.onecmd('ccboard backlog --json')
    assert json.loads(capsys.readouterr().out) == data
