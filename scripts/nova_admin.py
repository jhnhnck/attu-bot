#!/usr/bin/env python
# SPDX-License-Identifier: Apache-2.0
"""scripts.nova_admin | interactive admin repl for attu_server."""

import argparse
import cmd
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx


_CONFIG_SECTIONS = ('channels', 'epoch', 'roles', 'users', 'starboard', 'ccboard', 'intake', 'retention')


def _parse_message_id(arg: str) -> int | None:
    """parse a raw message id or a discord message link; return None if unrecognizable."""
    arg = arg.strip()
    if 'discord.com/channels/' in arg:
        parts = arg.rstrip('/').split('/')
        try:
            return int(parts[-1])
        except (ValueError, IndexError):
            return None
    try:
        return int(arg)
    except ValueError:
        return None


def _parse_message_link(link: str) -> tuple[int, int, int] | None:
    """parse a discord message link into (guild_id, channel_id, message_id)."""
    link = link.strip()
    if 'discord.com/channels/' not in link:
        return None
    parts = link.rstrip('/').split('/')
    try:
        return int(parts[-3]), int(parts[-2]), int(parts[-1])
    except (ValueError, IndexError):
        return None


@dataclass
class _AdminSession:
    """session state shared by all repl commands."""

    api_key: str
    server_url: str
    current_guild: dict | None = None  # {id, name, slug, role}
    channels: list[dict] = field(default_factory=list)  # [{id, name, slug, type}]
    roles: list[dict] = field(default_factory=list)  # [{id, name, slug}]

    def _request(self, client: httpx.Client, method: str, path: str, **kwargs: Any) -> Any:
        """make an authenticated request; print error and return None on non-2xx."""
        url = f'{self.server_url}{path}'
        headers = {'Authorization': f'Bearer {self.api_key}'}
        r = client.request(method, url, headers=headers, **kwargs)
        if r.is_success:
            return r.json()
        if r.status_code == 503 and path.endswith('/permissions'):
            print('guild permission audit unavailable (503). check bot startup and guild readiness')
            return None
        if r.status_code >= 500:
            print(f'error {r.status_code} on {method} {path}')
            return None
        try:
            detail = r.json().get('detail', r.text)
        except Exception:
            detail = r.text
        print(f'error {r.status_code}: {detail}')
        return None

    def get_guilds(self, client: httpx.Client) -> list[dict]:
        result = self._request(client, 'GET', '/api/admin/guilds')
        return result if isinstance(result, list) else []

    def ping(self, client: httpx.Client) -> bool:
        """verify the server is reachable and the api key is valid."""
        return self._request(client, 'GET', '/api/admin/ping') is not None

    def select_guild(self, client: httpx.Client, slug: str, *, load_cache: bool = True) -> bool:
        guilds = self.get_guilds(client)
        guild = next((g for g in guilds if g.get('slug') == slug), None)
        if guild is None:
            print(f'guild not found: {slug}')
            return False
        if not load_cache:
            self.current_guild = guild
            self.channels = []
            self.roles = []
            return True
        channels = self._request(client, 'GET', f'/api/admin/guilds/{slug}/channels')
        if channels is None:
            return False
        roles = self._request(client, 'GET', f'/api/admin/guilds/{slug}/roles')
        if roles is None:
            return False
        self.current_guild = guild
        self.channels = channels
        self.roles = roles
        return True

    def refresh(self, client: httpx.Client) -> bool:
        if not self.require_guild():
            return False
        slug = self.current_guild['slug']  # type: ignore[index]
        channels = self._request(client, 'GET', f'/api/admin/guilds/{slug}/channels')
        if channels is None:
            return False
        roles = self._request(client, 'GET', f'/api/admin/guilds/{slug}/roles')
        if roles is None:
            return False
        self.channels = channels
        self.roles = roles
        return True

    def resolve_channel_slug(self, slug: str) -> dict | None:
        return next((ch for ch in self.channels if ch.get('slug') == slug), None)

    def resolve_channel_name(self, name: str) -> dict | None:
        """look up a channel by slug or name fragment."""
        name = name.lstrip('#').lower()
        by_slug = next((ch for ch in self.channels if ch.get('slug') == name), None)
        if by_slug:
            return by_slug
        return next((ch for ch in self.channels if ch.get('name', '').lower() == name), None)

    def resolve_role_slug(self, slug: str) -> dict | None:
        return next((r for r in self.roles if r.get('slug') == slug), None)

    def require_guild(self) -> bool:
        if self.current_guild is None:
            print('no guild selected - run: guild use <slug>')
            return False
        return True

    def guild_slug(self) -> str:
        return self.current_guild['slug']  # type: ignore[index]

    def guild_id(self) -> int:
        return int(self.current_guild['id'])  # type: ignore[index]


class AdminCmd(cmd.Cmd):
    """nova-admin interactive repl."""

    prompt = 'nova-admin> '

    def do_playground(self, arg: str) -> None:
        """playground open: preview, confirm and apply the Playground opening settings."""
        if arg.strip() != 'open':
            print('usage: playground open')
            return
        try:
            if not self._open_playground():
                return
        except (RuntimeError, KeyError, ValueError, OSError, EOFError, httpx.HTTPError):
            print('opening stopped, inspect saved settings before retrying')
            return
        print('Playground settings verified')

    def _open_playground(self) -> bool:
        from datetime import datetime
        from zoneinfo import ZoneInfo

        root = Path(__file__).resolve().parents[1] / 'tests/fixtures'
        targets = json.loads((root / 'playground-permissions.json').read_text())
        board = json.loads((root / 'playground-ccboard.json').read_text())
        slug = 'jhns-playground'
        session = self.session
        session.current_guild = None
        session.channels = []
        session.roles = []
        if targets.pop('guild_slug') != slug or not session.select_guild(self.client, slug):
            raise RuntimeError
        if not session.current_guild or session.current_guild['role'] != 'secondary' or session.guild_slug() != slug or board['channel_id'] != targets['ccboard']:
            raise RuntimeError
        gid = str(session.guild_id())
        print(slug, gid)
        targets['guild_id'] = gid
        names = {str(row['id']): row['name'] for row in session.channels + session.roles}
        unresolved = []
        for key, value in targets.items():
            if key not in ('guild_id', 'emoji_host'):
                for item in value if isinstance(value, list) else [value]:
                    if item not in names:
                        unresolved.append((key, item))
                        continue
                    print(key, item, names[item])
        if unresolved:
            for key, item in unresolved:
                print(f'unresolved {key} [{item}]')
            print('opening stopped before any settings were saved. check the IDs and bot visibility')
            print(f'guild permissions --preview {root / "playground-permissions.json"}')
            return False

        def request(method, path, **kwargs):
            result = session._request(self.client, method, '/api/admin/' + path, **kwargs)
            if not isinstance(result, dict) or result.get('guild_id', gid) != gid:
                raise RuntimeError
            return result

        def permissions(body):
            report = request('POST', f'ops/{slug}/permissions', json=body)
            print(report.get('counts', {}))
            for check in report.get('checks', []):
                if check['status'] in {'missing', 'unknown'}:
                    print(check)
            if report.get('guild_id') != gid or report.get('ok') is not True:
                raise RuntimeError

        def setting(key, value):
            path = f'guilds/{slug}/config/{key}'
            print('applying', key)
            saved = request('PATCH', path, json={'value': value})
            actual = request('GET', path)
            if saved['key'] != key or actual['key'] != key or actual['value'] != saved['value']:
                print('readback mismatch', key)
                raise RuntimeError

        permissions({'preview': targets})
        if input('Verify guild, names, exclusions, board audience, private logs and published notice. Type the guild ID to apply: ').strip() != gid:
            raise RuntimeError
        intake = {'enabled': False, 'excluded': targets['excluded']}
        setting('intake', intake)
        for key in ('starboard.enabled', 'eggs', 'rotate_icon', 'rotate_logo_emoji', 'year_lookup'):
            setting(key, False)
        setting('ccboard', board)
        setting('profile', 'playground')
        for key in ('welcome', 'streak3', 'streak5', 'streak11', 'new_year'):
            setting('messages.' + key, None)
        for key in ('year_links', 'activity', 'meta_chat'):
            setting('channels.' + key, 0)
        setting('channels.canon_channels', [])
        setting('users.markers', [])
        for key, target in [('channels.general', 'welcome'), ('channels.logs', 'logs'), ('channels.announcements', 'announcements'), ('roles.announcements', 'announcement_role'), ('channels.year_vc', 'year_vc'), ('roles.bot_color', 'bot_color'), ('channels.lore_channels', 'markers')]:
            setting(key, targets[target])
        setting('wiki', {'endpoint': 'https://en.wikipedia.org/w/'})
        zone = 'America/New_York'
        year = datetime.now(ZoneInfo(zone)).year
        setting('gregorian', {'timezone': zone, 'initial_year': year, 'reminder_hour': 12})
        setting('year_lookup', True)
        setting('ccboard.enabled', True)
        permissions({})
        report = request('POST', f'ops/{slug}/retention')
        print(report)
        if report.get('guild_id') != gid or report.get('log_channel') != targets['logs'] or input('Review counts and confirm 30/90 retention by typing 30/90: ').strip() != '30/90':
            raise RuntimeError
        stats = request('GET', f'ops/{slug}/info/year-stats')
        print(stats)
        if stats.get('era') != 'AD' or stats.get('recorded_year') != year:
            raise RuntimeError
        setting('retention', '30/90')
        setting('intake', dict(intake, enabled=True))
        permissions({})
        return True

    def __init__(self, session: _AdminSession, client: httpx.Client) -> None:
        super().__init__()
        self.session = session
        self.client = client
        self._duplicate_review: tuple[int, str] | None = None

    def preloop(self) -> None:
        """bind ctrl+backspace without taking over the terminal's ordinary erase key."""
        if not self.use_rawinput or not sys.stdin.isatty():
            return
        try:
            import readline
            import termios
        except ImportError:
            return

        try:
            erase = termios.tcgetattr(sys.stdin)[6][termios.VERASE]
        except termios.error:
            return
        # terminals send either a control byte, CSI u or xterm modifyOtherKeys
        sequences = ['[127;5u', '[8;5u', '[27;5;127~', '[27;5;8~']
        if readline.backend == 'editline':
            key = '^?' if erase == b'\x08' else '^H'
            readline.parse_and_bind(f'bind {key} ed-delete-prev-word')
            for sequence in sequences:
                readline.parse_and_bind(f'bind ^[{sequence} ed-delete-prev-word')
        else:
            key = r'\C-?' if erase == b'\x08' else r'\C-h'
            readline.parse_and_bind(f'"{key}": backward-kill-word')
            for sequence in sequences:
                readline.parse_and_bind(rf'"\e{sequence}": backward-kill-word')

    def emptyline(self) -> None:
        """never repeat an admin operation on an empty line."""

    def onecmd(self, line: str) -> bool | None:
        try:
            return super().onecmd(line)
        except KeyboardInterrupt:
            print('\ninterrupted locally. check server state before retrying a change')
            return False

    # --- guild ---

    def _guild_permissions(self, arg: str) -> None:
        if not self.session.require_guild():
            return
        options = arg.split()
        as_json = '--json' in options
        if as_json:
            options.remove('--json')
        body = {}
        if options:
            if len(options) != 2 or options[0] != '--preview':
                print('usage: guild permissions [--preview file] [--json]')
                return
            try:
                preview = json.loads(Path(options[1]).read_text())
            except (OSError, ValueError):
                print('could not read permission preview JSON')
                return
            if not isinstance(preview, dict):
                print('expected a permission preview object')
                return
            if 'guild_slug' in preview:
                if preview.pop('guild_slug') != self.session.guild_slug():
                    print('preview belongs to another guild')
                    return
                preview.setdefault('guild_id', str(self.session.guild_id()))
            body['preview'] = preview
        slug = self.session.guild_slug()
        report = self.session._request(self.client, 'POST', f'/api/admin/ops/{slug}/permissions', json=body)
        if report is None:
            return
        if as_json:
            print(json.dumps(report, ensure_ascii=False))
            return
        mode = 'preview' if report['preview'] else 'current'
        result = 'ready' if report['ok'] else 'blocked'
        print(f'{slug} ({mode}) {result}')
        print('  '.join(f'{key}={value}' for key, value in report['counts'].items()))
        for check in report['checks']:
            if check['status'] != 'pass':
                print(f'{check["status"]} {check["feature"]} [{check["target_id"]}] {check["detail"]}')

    def do_guild(self, arg: str) -> None:
        """guild list | use <slug> [--no-cache] | channels | roles | permissions [--preview file] [--json] | retention | status | refresh."""
        parts = arg.split(None, 1)
        if not parts:
            print('usage: guild list | use <slug> [--no-cache] | channels | roles | permissions [--preview file] [--json] | retention | status | refresh')
            return
        sub = parts[0]
        rest = parts[1].strip() if len(parts) > 1 else ''

        if sub == 'list':
            guilds = self.session.get_guilds(self.client)
            if not guilds:
                print('(no guilds)')
            for g in guilds:
                active = ' *' if self.session.current_guild and self.session.current_guild.get('slug') == g.get('slug') else ''
                print(f'{g["slug"]:<30} {g["name"]}{active}')

        elif sub == 'use':
            args = rest.split()
            if not args or args[0].startswith('-') or args[1:] not in ([], ['--no-cache']):
                print('usage: guild use <slug> [--no-cache]')
                return
            slug = args[0]
            if self.session.select_guild(self.client, slug, load_cache=len(args) == 1):
                g = self.session.current_guild
                print(f'switched to {slug!r} ({g["name"]}, role={g.get("role")})')

        elif sub == 'retention' and not rest:
            if not self.session.require_guild():
                return
            slug = self.session.guild_slug()
            result = self.session._request(self.client, 'POST', f'/api/admin/ops/{slug}/retention')
            if result is not None:
                print(json.dumps(result, indent=2))

        elif sub == 'permissions':
            self._guild_permissions(rest)

        elif sub == 'channels':
            if not self.session.require_guild():
                return
            if not self.session.channels:
                print('(no channels cached - run: guild refresh)')
                return
            for ch in self.session.channels:
                print(f'{ch["slug"]:<30} {ch["name"]:<30} {ch["type"]}')

        elif sub == 'roles':
            if not self.session.require_guild():
                return
            if not self.session.roles:
                print('(no roles cached - run: guild refresh)')
                return
            for r in self.session.roles:
                print(f'{r["slug"]:<30} {r["name"]}')

        elif sub == 'status':
            if not self.session.require_guild():
                return
            g = self.session.current_guild
            print(f'guild:    {g["name"]}')
            print(f'slug:     {g["slug"]}')
            print(f'id:       {g["id"]}')
            print(f'role:     {g.get("role", "?")}')
            print(f'channels: {len(self.session.channels)} cached')
            print(f'roles:    {len(self.session.roles)} cached')

        elif sub == 'refresh':
            if self.session.refresh(self.client):
                print('channels and roles refreshed')

        else:
            print('usage: guild list | use <slug> [--no-cache] | channels | roles | permissions [--preview file] [--json] | retention | status | refresh')

    # --- config ---

    def do_config(self, arg: str) -> None:
        """config get <key> | set <key> <value> | list [section]."""
        parts = arg.split(None, 2)
        if not parts:
            print('usage: config get <key> | config set <key> <value> | config list [section]')
            return
        sub = parts[0]

        if sub == 'list':
            if not self.session.require_guild():
                return
            section = parts[1].strip() if len(parts) > 1 else ''
            if section:
                slug = self.session.guild_slug()
                result = self.session._request(self.client, 'GET', f'/api/admin/guilds/{slug}/config/{section}')
                if result is not None:
                    print(json.dumps(result['value'], indent=2))
            else:
                print('sections: ' + ', '.join(_CONFIG_SECTIONS))

        elif sub == 'get':
            if len(parts) < 2:
                print('usage: config get <key>')
                return
            if not self.session.require_guild():
                return
            key = parts[1]
            slug = self.session.guild_slug()
            result = self.session._request(self.client, 'GET', f'/api/admin/guilds/{slug}/config/{key}')
            if result is not None:
                print(f'{result["key"]} = {result["value"]!r}')

        elif sub == 'set':
            if len(parts) < 3:
                print('usage: config set <key> <value>')
                return
            if not self.session.require_guild():
                return
            key, raw_value = parts[1], parts[2]
            try:
                value: Any = json.loads(raw_value)
            except json.JSONDecodeError:
                value = raw_value
            slug = self.session.guild_slug()
            result = self.session._request(self.client, 'PATCH', f'/api/admin/guilds/{slug}/config/{key}', json={'value': value})
            if result is not None:
                print(f'set {result["key"]} = {result["value"]!r}')

        else:
            print('usage: config get <key> | config set <key> <value> | config list [section]')

    def do_profile(self, arg: str) -> None:
        """profile list | preview [name] | compare [name] | select <name> | set <key> <text> | reset <key>."""
        parts = arg.split(None, 2)
        if not parts or not self.session.require_guild():
            return
        action, *args = parts
        base = f'/api/admin/guilds/{self.session.guild_slug()}/config'
        if (action in {'select', 'reset'} and len(args) == 1) or (action == 'set' and len(args) == 2):
            key = 'profile' if action == 'select' else f'messages.{args[0]}'
            value = None if action == 'reset' else args[-1]
            result = self.session._request(self.client, 'PATCH', f'{base}/{key}', json={'value': value})
            if result is not None:
                print(json.dumps(result, ensure_ascii=False))
            return
        result = self.session._request(self.client, 'GET', f'{base}/profiles')
        if result is None:
            return
        data = result['value']
        if action == 'list':
            print(', '.join(data['profiles']))
            return
        name = args[0] if args else data['selected']
        if name not in data['profiles'] or action not in {'preview', 'compare'}:
            print(self.do_profile.__doc__)
            return
        current = data['effective']
        target = data['profiles'][name]
        if action == 'compare':
            print(json.dumps({k: [current[k], v] for k, v in target.items() if v != current[k]}, ensure_ascii=False, indent=2))
        else:
            example = {'user': '@Pat', 'role': '@Announcements', 'year': '2027', 'rockball': ':rockball:', 'rockball_player': ':rockball_player:', 'tieteran_wave': ':tieteran_wave:'}
            preview = {k: v.format(**example) for k, v in (target if args else current).items()}
            print(json.dumps(preview, ensure_ascii=False, indent=2))

    # --- feature ---

    def do_feature(self, arg: str) -> None:
        """feature list | on <name> | off <name>."""
        parts = arg.split(None, 1)
        if not parts:
            print('usage: feature list | on <name> | off <name>')
            return
        sub = parts[0]
        rest = parts[1].strip() if len(parts) > 1 else ''

        if sub == 'list':
            if not self.session.require_guild():
                return
            slug = self.session.guild_slug()
            result = self.session._request(self.client, 'GET', f'/api/admin/guilds/{slug}/features')
            if result is not None:
                for f in result.get('features', []):
                    state = 'on' if f['enabled'] else 'off'
                    print(f'{f["name"]:<20} {state}')

        elif sub in ('on', 'off'):
            if not rest:
                print(f'usage: feature {sub} <name>')
                return
            if not self.session.require_guild():
                return
            slug = self.session.guild_slug()
            action = 'enable' if sub == 'on' else 'disable'
            result = self.session._request(self.client, 'POST', f'/api/admin/guilds/{slug}/features/{rest}/{action}')
            if result is not None:
                state = 'on' if result.get('enabled') else 'off'
                print(f'feature {result["feature"]!r} -> {state}')

        else:
            print('usage: feature list | on <name> | off <name>')

    # --- reload ---

    def do_reload(self, arg: str) -> None:
        """reload guild | reload theme."""
        target = arg.strip()
        if target == 'guild':
            if not self.session.require_guild():
                return
            slug = self.session.guild_slug()
            result = self.session._request(self.client, 'POST', '/api/admin/reload/guild', json={'guild_slug': slug})
            if result is not None:
                print('guild reload triggered')
        elif target == 'theme':
            result = self.session._request(self.client, 'POST', '/api/admin/reload/theme')
            if result is not None:
                print('theme reload triggered')
        else:
            print('usage: reload guild | reload theme')

    # --- backfill ---

    def do_backfill(self, arg: str) -> None:
        """backfill channel <channel> | backfill guild [--days N]."""
        parts = arg.split()
        if not parts:
            print('usage: backfill channel <channel> | backfill guild [--days N]')
            return
        sub = parts[0]

        if sub == 'channel':
            if len(parts) < 2:
                print('usage: backfill channel <channel>')
                return
            if not self.session.require_guild():
                return
            channel_name = parts[1]
            ch = self.session.resolve_channel_name(channel_name)
            if ch is None:
                print(f'channel not found: {channel_name!r} (run: guild channels)')
                return
            slug = self.session.guild_slug()
            result = self.session._request(self.client, 'POST', f'/api/admin/ops/{slug}/backfill/channel', json={'channel_id': int(ch['id'])})
            if result is not None:
                print(f'scheduled: backfill channel #{ch["name"]} - check bot logs for progress')

        elif sub == 'guild':
            days = 1
            if '--days' in parts:
                idx = parts.index('--days')
                if idx + 1 < len(parts):
                    try:
                        days = int(parts[idx + 1])
                    except ValueError:
                        print('--days requires an integer')
                        return
            if not self.session.require_guild():
                return
            slug = self.session.guild_slug()
            result = self.session._request(self.client, 'POST', f'/api/admin/ops/{slug}/backfill/guild', json={'lookback_days': days})
            if result is not None:
                print(f'scheduled: backfill guild (last {days} days) - check bot logs for progress')

        else:
            print('usage: backfill channel <channel> | backfill guild [--days N]')

    # --- ccboard ---

    def _board_maintenance(self, sub: str, flags: list[str]) -> None:
        allowed = {
            'convert': [[], ['--confirm'], ['--confirm', '--resume']],
            'recover': [[], ['--confirm'], ['--resume'], ['--confirm', '--resume']],
            'regen': [[], ['--linked-only'], ['--linked-only', '--resume']],
            'status': [[]],
        }
        if flags not in allowed[sub]:
            print('usage: ccboard convert [--confirm [--resume]] | regen --linked-only [--resume] | regen | status | recover [--confirm] [--resume]')
            return
        if not self.session.require_guild():
            return
        slug = self.session.guild_slug()
        operation = 'regen-linked' if '--linked-only' in flags else sub
        body = {'resume': '--resume' in flags}
        if sub in ('convert', 'recover'):
            body['dry_run'] = '--confirm' not in flags
        result = self.session._request(self.client, 'POST', f'/api/admin/ops/{slug}/ccboard/{operation}', json=body)
        if result is None:
            return
        if operation == 'regen':
            print(f'marked {result["affected"]:,} entries dirty')
            return
        if result.get('state') == 'idle':
            print('no ccboard maintenance recorded')
            return
        if 'summary' in result:
            print(result['summary'])
            return
        recovery = result.get('operation') == 'recover'
        if recovery:
            mode = 'preview' if result['dry_run'] else 'apply'
            print(f'recover {mode} {result["state"]} - {result["completed"]:,}/{result["total"]:,} channels')
        elif 'state' in result:
            print(f'{result["operation"]} {result["state"]} - {result["completed"]:,}/{result["total"]:,} processed')
        for key, value in result['stats'].items():
            print(f'{key} = {value:,}')
        if result.get('reason'):
            print(result['reason'])
        if not recovery and result.get('dry_run'):
            print('preview only - verify the backup and pause both boards before --confirm')

    def _remove_duplicates(self, path: str, *, as_json: bool) -> None:
        review = self._duplicate_review
        self._duplicate_review = None
        if not review or review[0] != self.session.guild_id():
            print('run ccboard duplicates for this guild first')
            return
        result = self.session._request(self.client, 'POST', path, json={'confirm': True, 'revision': review[1]}, timeout=3600.0)
        if result is None:
            return
        if as_json:
            print(json.dumps(result, indent=2))
            return
        removed = result['deleted'] + result['missing'] + result['unposted']
        print(f'removed {removed} entries, deleted {result["deleted"]} posts, {result["missing"]} posts already missing, skipped {len(result["skipped"])}')
        for row in result['skipped']:
            print(f'skipped source {row["source"]} - {row["reason"]}')

    def _board_duplicates(self, flags: list[str]) -> None:
        if set(flags) - {'--confirm', '--json'} or len(flags) != len(set(flags)):
            print('usage: ccboard duplicates [--json] [--confirm]')
            return
        if not self.session.require_guild():
            return
        path = f'/api/admin/ops/{self.session.guild_slug()}/ccboard/duplicates'
        if '--confirm' in flags:
            self._remove_duplicates(path, as_json='--json' in flags)
            return
        self._duplicate_review = None
        report = self.session._request(self.client, 'GET', path, timeout=120.0)
        if report is None:
            return
        if report.get('revision'):
            self._duplicate_review = (self.session.guild_id(), report['revision'])
        if flags:
            print(json.dumps(report, indent=2))
            return
        for row in report['duplicates']:
            print(f'original   {row["original"] or "circular reference"}')
            print(f'source     {row["source"]}')
            print(f'duplicate  {row["post"] or "unposted"}')
            votes = row['votes']
            if votes is not None:
                print(f'votes      {len(votes["additional"])} additional, {len(votes["conflicts"])} conflicting, {votes["overlap"]} matching, {votes["ignored"]} ignored')

        posts = sum(row['post'] is not None for row in report['duplicates'])
        print(f'{len(report["duplicates"])} duplicate entries, {posts} published posts')

    def _board_backlog(self, flags: list[str]) -> None:
        if flags not in ([], ['--json']):
            print('usage: ccboard backlog [--json]')
            return
        if not self.session.require_guild():
            return
        slug = self.session.guild_slug()
        data = self.session._request(self.client, 'GET', f'/api/admin/ops/{slug}/ccboard/backlog')
        if data is None:
            return
        if flags:
            print(json.dumps(data, indent=2))
            return
        if not data['enabled'] or not data['intake']:
            print('processing paused - CCBoard or message intake disabled')
        print(f'{slug} - {data["dirty"]:,} pending of {data["total"]:,} entries')
        print(f'{data["settled"]:,} settled, {data["waiting"]:,} waiting for reactions to settle')
        print(f'unposted {data["unposted"]:,} - {data["qualifying"]:,} qualifying, {data["below_threshold"]:,} below threshold, {data["blocked_unposted"]:,} blocked')
        print(f'edits {data["edits"]:,} - {data["edits"] - data["blocked_edits"]:,} eligible, {data["blocked_edits"]:,} blocked')

    def do_ccboard(self, arg: str) -> None:
        """ccboard convert [--confirm [--resume]] | regen --linked-only [--resume] | regen | status | backlog [--json] | duplicates [--json] [--confirm] | purge <id> | recover [--confirm] [--resume] | cleanup [--confirm] | recount [<id>] [--confirm] | reactions <id>."""
        parts = arg.split()
        if not parts:
            print('usage: ccboard convert [--confirm [--resume]] | regen --linked-only [--resume] | regen | status | backlog [--json] | duplicates [--json] [--confirm] | purge <id> | recover [--confirm] [--resume] | cleanup [--confirm] | recount [<id>] [--confirm] | reactions <id>')
            return
        sub = parts[0]

        if sub in ('convert', 'regen', 'recover', 'status'):
            self._board_maintenance(sub, parts[1:])

        elif sub == 'backlog':
            self._board_backlog(parts[1:])

        elif sub == 'duplicates':
            self._board_duplicates(parts[1:])

        elif sub == 'purge':
            if len(parts) < 2:
                print('usage: ccboard purge <message-id-or-link>')
                return
            message_id = _parse_message_id(parts[1])
            if message_id is None:
                print(f'could not parse message id from {parts[1]!r}')
                return
            if not self.session.require_guild():
                return
            slug = self.session.guild_slug()
            result = self.session._request(self.client, 'POST', f'/api/admin/ops/{slug}/ccboard/purge', json={'message_id': message_id})
            if result is not None:
                post_note = ' + deleted post' if result.get('deleted_post') else ''
                print(f'purged entry {result["message_id"]}{post_note}')

        elif sub == 'cleanup':
            confirm = '--confirm' in parts
            if not self.session.require_guild():
                return
            slug = self.session.guild_slug()
            if not confirm:
                print('dry-run (pass --confirm to apply)')
            else:
                print('running (may take up to 90s)...')
            result = self.session._request(self.client, 'POST', f'/api/admin/ops/{slug}/ccboard/cleanup', json={'dry_run': not confirm})
            if result is not None:
                print(result['summary'])

        elif sub == 'recount':
            confirm = '--confirm' in parts
            remaining = [p for p in parts[1:] if p != '--confirm']
            message_id: int | None = None
            if remaining:
                message_id = _parse_message_id(remaining[0])
                if message_id is None:
                    print(f'could not parse message id from {remaining[0]!r}')
                    return
            if not self.session.require_guild():
                return
            slug = self.session.guild_slug()
            if not confirm:
                print('dry-run (pass --confirm to apply)')
            if message_id is None:
                print('running guild-wide (may take up to 90s)...')
            result = self.session._request(
                self.client,
                'POST',
                f'/api/admin/ops/{slug}/ccboard/recount',
                json={'message_id': str(message_id) if message_id is not None else None, 'dry_run': not confirm},
            )
            if result is not None:
                print(result['summary'])

        elif sub == 'reactions':
            if len(parts) < 2:
                print('usage: ccboard reactions <message-id-or-link>')
                return
            message_id = _parse_message_id(parts[1])
            if message_id is None:
                print(f'could not parse message id from {parts[1]!r}')
                return
            if not self.session.require_guild():
                return
            slug = self.session.guild_slug()
            result = self.session._request(self.client, 'GET', f'/api/admin/ops/{slug}/ccboard/reactions', params={'message_id': message_id})
            if result is not None:
                rows = result.get('reactions', [])
                if not rows:
                    print(f'no reactions for {result["message_id"]}')
                else:
                    print(f'{len(rows)} reaction(s) for {result["message_id"]}:')
                    for r in rows:
                        removed = ' [removed]' if r.get('removed') else ''
                        super_tag = ' [super]' if r.get('is_super') else ''
                        print(f'  {r["emoji_str"]} by {r["user_id"]} {r["point_value"]:+d}{super_tag}{removed}')

        else:
            print('usage: ccboard convert [--confirm [--resume]] | regen --linked-only [--resume] | regen | status | backlog [--json] | duplicates [--json] [--confirm] | purge <id> | recover [--confirm] [--resume] | cleanup [--confirm] | recount [<id>] [--confirm] | reactions <id>')

    # --- trigger ---

    def do_trigger(self, arg: str) -> None:
        """trigger logo | trigger year-links | trigger emoji-sync."""
        target = arg.strip()

        if target == 'logo':
            result = self.session._request(self.client, 'POST', '/api/admin/ops/trigger/logo')
            if result is not None:
                print('scheduled: logo update - check bot logs for progress')

        elif target == 'year-links':
            if not self.session.require_guild():
                return
            slug = self.session.guild_slug()
            result = self.session._request(self.client, 'POST', f'/api/admin/ops/{slug}/trigger/year-links')
            if result is not None:
                print('scheduled: year-links rebuild - check bot logs for progress')

        elif target == 'emoji-sync':
            result = self.session._request(self.client, 'POST', '/api/admin/ops/trigger/emoji-sync')
            if result is not None:
                egg = ', '.join(result.get('egg_emojis', []))
                progress = ', '.join(result.get('progress_emojis', []))
                print(f'done: egg={egg} | progress={progress}')

        else:
            print('usage: trigger logo | trigger year-links | trigger emoji-sync')

    # --- info ---

    def do_info(self, arg: str) -> None:
        """info version | info year-stats | info epoch | info scheduler."""
        target = arg.strip()

        if target == 'version':
            result = self.session._request(self.client, 'GET', '/api/admin/ops/info/version')
            if result is not None:
                print(f'{result["title"]} {result["version"]} ({result["schema"]})')
                print(f'python:    {result["python"]}')
                print(f'distro:    {result["distro"]}')
                print(f'built:     {result["build_time"]}')

        elif target == 'year-stats':
            if not self.session.require_guild():
                return
            slug = self.session.guild_slug()
            result = self.session._request(self.client, 'GET', f'/api/admin/ops/{slug}/info/year-stats')
            if result is not None:
                print(f'current year:  {result["current_year"]} {result.get("era", "PC")}')
                print(f'elapsed days:  {result["elapsed_days"]}')
                print(f'epoch time:    {result["epoch_time"]} (year {result["epoch_year"]} {result.get("era", "PC")})')
                span_d = result['year_span_duration']
                print(f'year span:     {result["year_span_start"]} - {result["year_span_end"]} ({span_d} days)')

        elif target == 'epoch':
            if not self.session.require_guild():
                return
            slug = self.session.guild_slug()
            result = self.session._request(self.client, 'GET', f'/api/admin/ops/{slug}/info/epoch')
            if result is not None:
                rollover_h = result['rollover_minutes'] // 60
                rollover_m = result['rollover_minutes'] % 60
                print(f'time:     {result["time"]}')
                print(f'year:     {result["year"]} {result.get("era", "PC")}')
                print(f'length:   {result["length"]} days')
                print(f'paused:   {result["paused"]}')
                print(f'rollover: {rollover_h:02d}:{rollover_m:02d}')

        elif target == 'scheduler':
            result = self.session._request(self.client, 'GET', '/api/admin/ops/info/scheduler')
            if result is not None:
                tasks = result.get('running', [])
                print(f'running ({result["count"]}): {", ".join(tasks) if tasks else "(none)"}')

        else:
            print('usage: info version | info year-stats | info epoch | info scheduler')

    # --- inspect ---

    def do_inspect(self, arg: str) -> None:
        """inspect message <discord-message-link> [--json]"""
        match arg.split():
            case ['message', link] if not link.startswith('-'):
                as_json = False
            case ['message', link, '--json'] | ['message', '--json', link] if not link.startswith('-'):
                as_json = True
            case _:
                print('usage: inspect message <discord-message-link> [--json]')
                return
        parsed = _parse_message_link(link)
        if parsed is None:
            print('could not parse message link - expected: https://discord.com/channels/GUILD/CHANNEL/MESSAGE')
            return
        guild_id, channel_id, message_id = parsed
        result = self.session._request(
            self.client,
            'GET',
            '/api/admin/ops/inspect/message',
            params={'guild_id': guild_id, 'channel_id': channel_id, 'message_id': message_id},
        )
        if result is not None and as_json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        elif result is not None:
            print(f'message:  {result["id"]}')
            print(f'author:   {result["author"]["name"]} ({result["author"]["id"]})')
            print(f'channel:  {result["channel_id"]}')
            ts = result.get('timestamp', '')
            print(f'time:     {ts}')
            content = result.get('content', '')
            if content:
                preview = (content[:200] + '...') if len(content) > 200 else content
                print(f'content:  {preview}')
            if result.get('attachments'):
                for a in result['attachments']:
                    print(f'attach:   {a["filename"]}')
            if result.get('reactions'):
                rxn = ' '.join(f'{r["emoji"]}x{r["count"]}' for r in result['reactions'])
                print(f'reactions:{rxn}')
            if result.get('embeds'):
                print(f'embeds:   {len(result["embeds"])}')

    # --- exit ---

    def do_exit(self, arg: str) -> bool:
        """exit the repl."""
        return True

    def do_EOF(self, arg: str) -> bool:
        """exit on ctrl-d."""
        print()
        return True


def main() -> int:
    parser = argparse.ArgumentParser(
        prog='nova_admin',
        description='interactive admin repl for attu_server',
    )
    parser.add_argument(
        '--api-key',
        default=os.environ.get('ATTU_ADMIN_KEY'),
        help='admin API key (or set $ATTU_ADMIN_KEY)',
    )
    parser.add_argument(
        '--server',
        default=os.environ.get('ATTU_SERVER_URL', 'http://localhost:8000'),
        help='attu_server base URL (or set $ATTU_SERVER_URL; default: http://localhost:8000)',
    )
    args = parser.parse_args()

    if not args.api_key:
        print('error: no API key - set --api-key or $ATTU_ADMIN_KEY', file=sys.stderr)
        return 1

    session = _AdminSession(api_key=args.api_key, server_url=args.server)
    # no read timeout so long-running ops (90s budget + latency) don't time out at the client
    with httpx.Client(timeout=httpx.Timeout(30.0, read=None)) as client:
        try:
            reachable = session.ping(client)
        except KeyboardInterrupt:
            print()
            return 130
        except httpx.TransportError as e:
            print(f'error: cannot reach {args.server} - {e}', file=sys.stderr)
            return 1
        if not reachable:
            return 1
        try:
            AdminCmd(session, client).cmdloop()
        except KeyboardInterrupt:
            print()
            return 130
    return 0


if __name__ == '__main__':
    sys.exit(main())
