# SPDX-License-Identifier: Apache-2.0
"""tests.python.unit.test_deploy | tests for the deploy script."""

import json
import re
import runpy
import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch

import deploy
import pytest
from deploy import abort, check_container_health, compute_new_version, deploy_only_run, parse_version, rebuild_and_check
from freezegun import freeze_time


def _proc(returncode: int = 0, stdout: str = '', stderr: str = '') -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


# --- parse_version ---


class TestParseVersion:
    def test_returns_version_and_assignment(self):
        content = "# comment\n__version__ = '1.2.3'\n"
        ver, assignment = parse_version(content)
        assert ver == '1.2.3'
        assert assignment == "__version__ = '1.2.3'"

    def test_missing_version_aborts(self):
        with pytest.raises(SystemExit) as exc_info:
            parse_version('# no version here\n')
        assert exc_info.value.code == 1


# --- compute_new_version ---


class TestComputeNewVersion:
    def test_minor_bump_two_part(self):
        with patch('deploy.compute_attu_year', return_value=1):
            ver, tag = compute_new_version('1.2', 'minor')
        assert ver == '1.3'
        assert tag == '1.3.0'

    def test_minor_bump_three_part(self):
        # patch part is stripped; base is still bumped
        with patch('deploy.compute_attu_year', return_value=1):
            ver, tag = compute_new_version('1.2.1', 'minor')
        assert ver == '1.3'
        assert tag == '1.3.0'

    def test_minor_bump_attu_year_rollover(self):
        # when attu year has advanced, major resets and minor starts at 0
        with patch('deploy.compute_attu_year', return_value=2):
            ver, tag = compute_new_version('1.9', 'minor')
        assert ver == '2.0'
        assert tag == '2.0.0'

    @pytest.mark.parametrize('current', ['90.2', '85.1.5'])
    def test_patch_bump_starts_new_year(self, current):
        with patch('deploy.compute_attu_year', return_value=91):
            assert compute_new_version(current, 'patch') == ('91.0', '91.0.0')

    def test_patch_bump_keeps_current_major_for_older_epoch(self):
        with patch('deploy.compute_attu_year', return_value=90), patch('deploy.git_cmd', return_value='91.0.0'):
            assert compute_new_version('91.0', 'patch') == ('91.0.1', '91.0.1')

    def test_patch_bump_no_existing_tags(self):
        with patch('deploy.compute_attu_year', return_value=1), patch('deploy.git_cmd', return_value=''):
            ver, tag = compute_new_version('1.2', 'patch')
        assert ver == '1.2.0'
        assert tag == '1.2.0'

    def test_patch_bump_increments_beyond_max(self):
        with patch('deploy.compute_attu_year', return_value=1), patch('deploy.git_cmd', return_value='1.2.0\n1.2.1\n1.2.2'):
            ver, tag = compute_new_version('1.2', 'patch')
        assert ver == '1.2.3'
        assert tag == '1.2.3'

    def test_patch_bump_ignores_unrelated_tags(self):
        # tags from a different major.minor must not affect the result
        with patch('deploy.compute_attu_year', return_value=1), patch('deploy.git_cmd', return_value='1.1.9\n1.3.0\notherformat'):
            ver, tag = compute_new_version('1.2', 'patch')
        assert ver == '1.2.0'
        assert tag == '1.2.0'


# --- check_container_health ---


class TestCheckContainerHealth:
    _cwd = Path('/fake')

    def _run(self, stdout: str = '', returncode: int = 0, stderr: str = '') -> list[str]:
        with patch('deploy.subprocess.run', return_value=_proc(returncode, stdout, stderr)):
            return check_container_health(self._cwd)

    def test_all_healthy_returns_empty(self):
        data = json.dumps([{'Name': 'bot', 'State': 'running', 'Health': 'healthy'}])
        assert self._run(data) == []

    def test_running_no_health_field_is_ok(self):
        data = json.dumps([{'Name': 'bot', 'State': 'running'}])
        assert self._run(data) == []

    def test_exited_container_is_problem(self):
        data = json.dumps([{'Name': 'bot', 'State': 'exited'}])
        problems = self._run(data)
        assert problems == ['bot: state=exited']

    def test_dead_container_is_problem(self):
        data = json.dumps([{'Name': 'bot', 'State': 'dead'}])
        problems = self._run(data)
        assert problems == ['bot: state=dead']

    def test_unhealthy_container_is_problem(self):
        data = json.dumps([{'Name': 'bot', 'State': 'running', 'Health': 'unhealthy'}])
        problems = self._run(data)
        assert problems == ['bot: health=unhealthy']

    def test_multiple_problems_all_reported(self):
        data = json.dumps([
            {'Name': 'bot', 'State': 'exited'},
            {'Name': 'db', 'State': 'running', 'Health': 'unhealthy'},
        ])
        problems = self._run(data)
        assert 'bot: state=exited' in problems
        assert 'db: health=unhealthy' in problems
        assert len(problems) == 2

    def test_docker_compose_failure_returns_error(self):
        problems = self._run(stdout='', returncode=1, stderr='permission denied')
        assert len(problems) == 1
        assert 'docker compose ps failed' in problems[0]

    def test_unparseable_json_returns_error(self):
        problems = self._run(stdout='not valid json at all')
        assert len(problems) == 1
        assert 'could not parse' in problems[0]

    def test_jsonl_format_parsed_correctly(self):
        # one JSON object per line (JSONL), not an array
        lines = '\n'.join([
            json.dumps({'Name': 'bot', 'State': 'running'}),
            json.dumps({'Name': 'db', 'State': 'exited'}),
        ])
        problems = self._run(lines)
        assert problems == ['db: state=exited']

    def test_json_array_format_parsed_correctly(self):
        data = json.dumps([
            {'Name': 'bot', 'State': 'running'},
            {'Name': 'db', 'State': 'running'},
        ])
        assert self._run(data) == []

    def test_empty_output_returns_empty(self):
        assert self._run('') == []

    def test_service_name_falls_back_to_service_key(self):
        data = json.dumps([{'Service': 'worker', 'State': 'exited'}])
        problems = self._run(data)
        assert problems == ['worker: state=exited']

    def test_service_name_falls_back_to_question_mark(self):
        data = json.dumps([{'State': 'dead'}])
        problems = self._run(data)
        assert problems == ['?: state=dead']


# --- pyproject.toml version bump regex ---


class TestPyprojectVersionBump:
    """the deploy script uses re.sub to update the version in pyproject.toml"""

    _pattern = r'^version = "[^"]+"'

    def test_replaces_version_line(self):
        content = '[project]\nname = "nova_core"\nversion = "1.2"\ndescription = "a bot"\n'
        result = re.sub(self._pattern, 'version = "1.3"', content, count=1, flags=re.MULTILINE)
        assert 'version = "1.3"' in result
        assert 'version = "1.2"' not in result

    def test_preserves_other_lines(self):
        content = '[project]\nname = "nova_core"\nversion = "1.2"\ndescription = "a bot"\n'
        result = re.sub(self._pattern, 'version = "1.3"', content, count=1, flags=re.MULTILINE)
        assert 'name = "nova_core"' in result
        assert 'description = "a bot"' in result

    def test_only_replaces_first_match(self):
        content = '[project]\nversion = "1.2"\n\n[tool.other]\nversion = "0.9"\n'
        result = re.sub(self._pattern, 'version = "1.3"', content, count=1, flags=re.MULTILINE)
        assert result.count('version = "1.3"') == 1
        assert 'version = "0.9"' in result


# --- abort ---


class TestAbort:
    def test_exits_with_code_1(self):
        with pytest.raises(SystemExit) as exc_info:
            abort('something went wrong')
        assert exc_info.value.code == 1

    def test_message_written_to_stderr(self, capsys):
        with pytest.raises(SystemExit):
            abort('something went wrong')
        captured = capsys.readouterr()
        assert 'something went wrong' in captured.err


# --- rebuild_and_check ---


class TestRebuildAndCheck:
    """prod_dir is a worktree; the host reads its commit and hands it to docker compose as an env var."""

    def test_env_carries_git_commit(self):
        with (
            patch('deploy.git_cmd', return_value='a3eebb4'),
            patch('deploy.run_cmd') as run_cmd_mock,
            patch('deploy.time.sleep'),
            patch('deploy.check_container_health', return_value=[]),
        ):
            rebuild_and_check('test')
            assert run_cmd_mock.call_args.kwargs['env']['GIT_COMMIT'] == 'a3eebb4'


# --- deploy_only_run ---


class TestDeployOnlyRun:
    """resume-deploy path: trunk is already at the new tag; just restart + push (with rollback on failure)"""

    def _patches(self, *, dirty: str = '', tests_raise: Exception | None = None, restart_raise: Exception | None = None, health: list[str] | None = None, push_error: BaseException | None = None):
        """build the stack of patches the deploy_only_run path needs"""
        health = health or []

        def fake_git(args, cwd=None):
            if args[0] == 'push' and push_error:
                raise push_error
            values = {
                'status': dirty,
                'rev-parse': 'a3eebb4' if '--short' in args else 'abc123',
                'describe': '78.2.0',
                'branch': 'prod',
                'ls-remote': 'old refs/heads/trunk\nold refs/heads/prod',
            }
            return values.get(args[0], '')

        def fake_run_cmd(*_a, **_kw):
            if tests_raise is not None:
                raise tests_raise
            return ''

        # only the bare ['docker', 'compose', 'up', ...] subprocess.run calls go through this mock; tests path goes through run_cmd above
        def fake_subprocess_run(cmd, *_a, **kw):
            if cmd[:3] == ['docker', 'compose', 'up'] and restart_raise is not None and kw.get('check', False) is not False:
                # only the initial restart raises, not the rollback rebuild (which uses check=False)
                raise restart_raise
            return subprocess.CompletedProcess(args=cmd, returncode=0)

        return [
            patch('deploy.git_cmd', side_effect=fake_git),
            patch('deploy.run_cmd', side_effect=fake_run_cmd),
            patch('deploy.subprocess.run', side_effect=fake_subprocess_run),
            patch('deploy.time.sleep'),
            patch('deploy.check_container_health', return_value=health),
        ]

    def _enter(self, patches):
        return [p.start() for p in patches]

    def _exit(self, patches):
        for p in patches:
            p.stop()

    def test_happy_path_pushes_trunk(self):
        patches = self._patches()
        mocks = self._enter(patches)
        try:
            git_mock, run_cmd_mock, subprocess_mock, sleep_mock, health_mock = mocks
            deploy_only_run(skip_tests=False, dry_run=False)

            # tests ran, containers restarted, health checked, push happened
            assert run_cmd_mock.called
            restart_calls = [c for c in subprocess_mock.call_args_list if c[0][0][:3] == ['docker', 'compose', 'up']]
            assert len(restart_calls) == 1
            sleep_mock.assert_called_once_with(60)
            health_mock.assert_called_once()
            push_calls = [c for c in git_mock.call_args_list if c[0][0][0] == 'push']
            assert [call.args[0] for call in push_calls] == [['push', '--atomic', 'origin', 'abc123:refs/heads/trunk', 'abc123:refs/heads/prod', 'refs/tags/78.2.0']]
        finally:
            self._exit(patches)

    @pytest.mark.parametrize(('error', 'code'), [(RuntimeError('rejected'), 1), (KeyboardInterrupt(), 130)])
    def test_publication_failure_preserves_healthy_release(self, error, code, capsys):
        patches = self._patches(push_error=error)
        git, _, process, _, health = self._enter(patches)
        try:
            with pytest.raises(SystemExit) as exc:
                deploy_only_run(skip_tests=True)
            assert exc.value.code == code
            health.assert_called_once()
            assert [call.args[0][:3] for call in process.call_args_list] == [['docker', 'compose', 'up']]
            assert all(call.args[0][0] not in ('reset', 'tag') for call in git.call_args_list)
            assert 'git push --atomic' in capsys.readouterr().err
        finally:
            self._exit(patches)

    def test_dirty_trunk_aborts_before_any_action(self):
        patches = self._patches(dirty=' M nova_core/foo.py\n')
        mocks = self._enter(patches)
        try:
            _, run_cmd_mock, subprocess_mock, sleep_mock, _ = mocks
            with pytest.raises(SystemExit) as exc:
                deploy_only_run()
            assert exc.value.code == 1
            run_cmd_mock.assert_not_called()
            sleep_mock.assert_not_called()
            subprocess_mock.assert_not_called()
        finally:
            self._exit(patches)

    def test_skip_tests_omits_test_run(self):
        patches = self._patches()
        mocks = self._enter(patches)
        try:
            _, run_cmd_mock, _, _, _ = mocks
            deploy_only_run(skip_tests=True, dry_run=False)
            run_cmd_mock.assert_not_called()
        finally:
            self._exit(patches)

    def test_unhealthy_containers_trigger_rollback(self):
        patches = self._patches(health=['bot: state=exited'])
        mocks = self._enter(patches)
        try:
            _, _, subprocess_mock, _, _ = mocks
            with pytest.raises(SystemExit) as exc:
                deploy_only_run(skip_tests=True, dry_run=False)
            assert exc.value.code == 1

            # rollback ran: git reset --hard + docker compose up
            reset_calls = [c for c in subprocess_mock.call_args_list if c[0][0][:3] == ['git', 'reset', '--hard']]
            rebuild_calls = [c for c in subprocess_mock.call_args_list if c[0][0][:3] == ['docker', 'compose', 'up']]
            assert len(reset_calls) == 1
            assert reset_calls[0][0][0] == ['git', 'reset', '--hard', 'abc123']
            # one initial restart + one rollback rebuild
            assert len(rebuild_calls) == 2
        finally:
            self._exit(patches)

    def test_restart_env_carries_git_commit(self):
        """the restart's env carries GIT_COMMIT from the host, not from git inside the build stage."""
        patches = self._patches()
        mocks = self._enter(patches)
        try:
            _, _, subprocess_mock, _, _ = mocks
            deploy_only_run(skip_tests=True, dry_run=False)

            restart_calls = [c for c in subprocess_mock.call_args_list if c[0][0][:3] == ['docker', 'compose', 'up']]
            assert len(restart_calls) == 1
            assert restart_calls[0].kwargs['env']['GIT_COMMIT'] == 'a3eebb4'
        finally:
            self._exit(patches)

    def test_rollback_rebuild_env_carries_git_commit(self):
        patches = self._patches(health=['bot: state=exited'])
        mocks = self._enter(patches)
        try:
            _, _, subprocess_mock, _, _ = mocks
            with pytest.raises(SystemExit):
                deploy_only_run(skip_tests=True, dry_run=False)

            rebuild_calls = [c for c in subprocess_mock.call_args_list if c[0][0][:3] == ['docker', 'compose', 'up']]
            assert len(rebuild_calls) == 2
            for call in rebuild_calls:
                assert call.kwargs['env']['GIT_COMMIT'] == 'a3eebb4'
        finally:
            self._exit(patches)

    def test_dry_run_skips_subprocess_and_push(self):
        patches = self._patches()
        mocks = self._enter(patches)
        try:
            git_mock, _, subprocess_mock, sleep_mock, health_mock = mocks
            deploy_only_run(skip_tests=True, dry_run=True)
            subprocess_mock.assert_not_called()
            sleep_mock.assert_not_called()
            health_mock.assert_not_called()
            push_calls = [c for c in git_mock.call_args_list if c[0][0][0] == 'push']
            assert push_calls == []
        finally:
            self._exit(patches)


# --- pyproject lock file in bump commit ---


class TestUvLockInBumpCommit:
    """the bump commit step git-adds uv.lock alongside __init__.py and pyproject.toml so lockfile updates ride along"""

    def test_uv_lock_in_git_add_call(self):
        import deploy as _deploy

        source = Path(_deploy.__file__).read_text()
        # locate the commit-and-tag step and confirm uv.lock is included in the git add invocation
        match = re.search(r"git_cmd\(\['add',\s*str\(version_file\),\s*str\(pyproject_file\),\s*str\(lock_file\)\]\)", source)
        assert match is not None, 'expected git add to include uv.lock alongside version_file and pyproject_file'

    def test_relocks_before_committing(self):
        """git-adding uv.lock is inert unless the bump step regenerates it first"""
        import deploy as _deploy

        source = Path(_deploy.__file__).read_text()
        relock = re.search(r"run_cmd\(\['uv', 'lock'\], cwd=dev_dir\)", source)
        assert relock is not None, 'expected the bump step to run `uv lock` after rewriting pyproject.toml'

        bump = source.index('pyproject_file.write_text(pyproject_updated)')
        add = source.index("'add', str(version_file)")
        assert bump < relock.start() < add, '`uv lock` must run after the pyproject rewrite and before the git add'

    def test_lock_restored_when_commit_fails(self):
        """a failed commit rolls the lock back alongside __init__.py and pyproject.toml"""
        import deploy as _deploy

        source = Path(_deploy.__file__).read_text()
        assert 'lock_file.write_text(lock_content)' in source, 'expected the rollback paths to restore uv.lock'
        assert source.count('lock_file.write_text(lock_content)') == 2, 'expected both the commit-failure and interrupt rollbacks to restore uv.lock'


# --- GIT_COMMIT env in the --deploy main flow ---


class TestDeployFlowGitCommitEnv:
    """the __main__ block's docker compose calls aren't in a testable function; check via source instead."""

    def test_both_docker_compose_up_calls_pass_build_env(self):
        import deploy as _deploy

        source = Path(_deploy.__file__).read_text()
        main_block = source[source.index("if __name__ == '__main__':") :]
        calls = re.findall(r'subprocess\.run\(\s*\[.docker., .compose., .up.,[^)]*\)', main_block, re.DOTALL)
        assert len(calls) == 2, 'expected exactly one initial restart and one rollback rebuild'
        for call in calls:
            assert 'env=build_env(prod_dir)' in call


@pytest.mark.parametrize('branch', ['trunk', 'prod'])
def test_preflight_rejects_stale_branch(branch):
    refs = {'refs/heads/trunk': 'one', 'refs/heads/prod': 'two'}

    def check(args, cwd):
        if args[-1] == f'refs/heads/{branch}' and args[-2] == refs[args[-1]]:
            raise RuntimeError('not an ancestor')
        return ''

    with patch('deploy._remote_refs', return_value=refs), patch('deploy.git_cmd', side_effect=check), pytest.raises(SystemExit):
        deploy._preflight()


def test_preflight_rejects_diverged_worktrees():
    refs = {'refs/heads/trunk': 'one', 'refs/heads/prod': 'two'}
    with patch('deploy._remote_refs', return_value=refs), patch('deploy.git_cmd', side_effect=['', '', RuntimeError()]), pytest.raises(SystemExit):
        deploy._preflight()


@pytest.mark.parametrize('position', [0, 1, 2])
def test_release_ref_changed_during_deploy(position):
    revisions = ['abc'] * 3
    revisions[position] = 'other'
    with patch('deploy.git_cmd', side_effect=revisions) as git, pytest.raises(SystemExit):
        deploy._publish_release('1.2.3', 'abc')
    assert all(call.args[0][0] != 'push' for call in git.call_args_list)


def test_resume_rejects_conflicting_remote_tag():
    with patch('deploy._preflight', return_value={'refs/tags/1.2.3': 'other'}), patch('deploy.git_cmd', side_effect=['1.2.3', 'abc', 'abc', 'abc', 'abc']), pytest.raises(SystemExit):
        deploy._resume_tag('abc')


def _deploy_fixture(tmp_path, monkeypatch):
    trunk = tmp_path / 'trunk'
    prod = tmp_path / 'prod'
    remote = tmp_path / 'origin.git'
    trunk.mkdir()
    monkeypatch.chdir(trunk)
    monkeypatch.setenv('HOME', str(tmp_path))
    (tmp_path / '.attu-epoch.toml').write_text('[epoch]\ntime = 0\nyear = 1\nlength = 21\nrollover_minutes = 0\n')
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', '/dev/null')
    monkeypatch.setenv('GIT_CONFIG_NOSYSTEM', '1')
    git = deploy.git_cmd
    git(['init', '-b', 'trunk'])
    git(['config', 'user.name', 'test'])
    git(['config', 'user.email', 'test@example.org'])
    git(['init', '--bare', str(remote)])
    git(['remote', 'add', 'origin', str(remote)])
    script = trunk / 'scripts/deploy.py'
    script.parent.mkdir()
    script.write_text(Path(deploy.__file__).read_text().replace("Path('/srv/services/doom-bot')", f'Path({str(prod)!r})'))
    bot = trunk / 'apps/bot'
    (bot / 'nova_core').mkdir(parents=True)
    (bot / 'nova_core/__init__.py').write_text("__version__ = '1.0'\n")
    (bot / 'pyproject.toml').write_text('version = "1.0"\n')
    (trunk / 'uv.lock').write_text('')
    git(['add', '.'])
    git(['commit', '-m', 'previous release'])
    git(['tag', '1.0.0'])
    git(['worktree', 'add', '-b', 'prod', str(prod)])
    git(['commit', '--allow-empty', '-m', 'next change'])
    git(['push', 'origin', 'trunk', 'prod', '1.0.0'])
    return script, remote


@pytest.mark.skipif(shutil.which('git') is None, reason='the container test image omits the host git client')
@freeze_time('1970-01-02')
def test_bump_rejected_atomically_then_resumed(tmp_path, monkeypatch, capsys):
    """real git worktrees and bare remote exercise publication with the build, lock and health wait simulated."""
    script, remote = _deploy_fixture(tmp_path, monkeypatch)
    git = deploy.git_cmd
    before = git(['ls-remote', '--refs', 'origin'])
    hook = remote / 'hooks/update'
    hook.write_text('#!/bin/sh\n[ "$1" != refs/tags/1.0.1 ]\n')
    hook.chmod(0o700)
    run = subprocess.run
    builds = []
    test_runs = []

    def simulate_build(command, **kwargs):
        if command[0] == 'git':
            return run(command, **kwargs)
        if command[0] == 'docker' and 'up' in command:
            builds.append(command)
        if command[0] == 'docker' and command[-1] == 'tests':
            test_runs.append(kwargs['cwd'])
        assert command[0] in {'docker', 'uv'}
        return _proc(stdout='[]')

    monkeypatch.setattr(subprocess, 'run', simulate_build)
    monkeypatch.setattr('time.sleep', lambda _: None)
    monkeypatch.setattr('sys.argv', [str(script), 'patch', '--deploy'])
    with pytest.raises(SystemExit) as failure:
        runpy.run_path(str(script), run_name='__main__')
    assert failure.value.code == 1
    assert test_runs == [tmp_path / 'trunk', tmp_path / 'prod']
    assert git(['log', '-1', '--format=%s']) == 'chore(deploy): bump version to 1.0.1'
    assert len(builds) == 1
    assert git(['ls-remote', '--refs', 'origin']) == before
    release = git(['rev-parse', '1.0.1'])
    assert git(['rev-parse', 'prod']) == git(['rev-parse', 'trunk']) == release
    report = capsys.readouterr().err
    assert 'unconfirmed' in report
    assert 'origin refs/tags/1.0.1: absent or hidden' in report
    hook.unlink()
    monkeypatch.setattr('sys.argv', [str(script), '--deploy', '--no-tests'])
    with pytest.raises(SystemExit) as success:
        runpy.run_path(str(script), run_name='__main__')
    assert success.value.code == 0
    for ref in ('refs/heads/trunk', 'refs/heads/prod', 'refs/tags/1.0.1'):
        assert git(['rev-parse', ref], cwd=remote) == release


def test_partial_publication_report(capsys):
    refs = {'refs/heads/trunk': 'abc', 'refs/heads/prod': 'abc'}
    with patch('deploy._remote_refs', return_value=refs), patch('deploy.git_cmd', return_value='abc'):
        deploy._report_publication('1.0.1', 'abc')
    report = capsys.readouterr().err
    assert report.count('matches release') == 2
    assert 'origin refs/tags/1.0.1: absent or hidden' in report


@pytest.mark.parametrize('mode', ['dry', 'success', 'minor', 'reject', 'failed-lock', 'missing-trunk', 'new-year'])
@freeze_time('1970-01-02')
def test_registry_release_without_production_checkout(tmp_path, monkeypatch, mode):
    """real git publication against a bare remote, with uv simulated and no local Docker calls allowed."""
    script, remote = _deploy_fixture(tmp_path, monkeypatch)
    if mode == 'new-year':
        (tmp_path / '.attu-epoch.toml').write_text('[epoch]\ntime = 0\nyear = 1\nlength = 1\nrollover_minutes = 0\n')
    tag = {'new-year': '2.0.0', 'minor': '1.1.0'}.get(mode, '1.0.1')
    git = deploy.git_cmd
    git(['worktree', 'remove', str(tmp_path / 'prod')])
    git(['branch', '-d', 'prod'])
    if mode == 'reject':
        hook = remote / 'hooks/update'
        hook.write_text('#!/bin/sh\nexit 1\n')
        hook.chmod(0o700)
    if mode == 'missing-trunk':
        git(['update-ref', '-d', 'refs/heads/trunk'], cwd=remote)
    before = git(['ls-remote', '--refs', 'origin'])
    head = git(['rev-parse', 'HEAD'])
    run = subprocess.run
    calls = []

    def simulate(command, **kwargs):
        if command[0] == 'git':
            return run(command, **kwargs)
        calls.append(command)
        return _proc(returncode=int(mode == 'failed-lock'))

    monkeypatch.setattr(subprocess, 'run', simulate)
    argv = [str(script), 'minor' if mode == 'minor' else 'patch', '--release']
    if mode == 'dry':
        argv.append('--dry-run')
    monkeypatch.setattr('sys.argv', argv)
    with pytest.raises(SystemExit) as result:
        runpy.run_path(str(script), run_name='__main__')
    assert result.value.code == int(mode not in {'dry', 'success', 'minor', 'new-year'})
    if mode in {'dry', 'missing-trunk'}:
        assert not calls
    else:
        assert calls == [['uv', 'lock']]
    if mode in {'success', 'minor', 'reject', 'new-year'}:
        assert git(['log', '-1', '--format=%s']) == f'chore(deploy): release {tag}'
        assert git(['rev-parse', tag]) == git(['rev-parse', 'HEAD']) != head
    else:
        assert git(['rev-parse', 'HEAD']) == head
        assert not git(['tag', '--list', tag])
    if mode in {'success', 'minor', 'new-year'}:
        assert git(['rev-parse', 'refs/heads/trunk'], cwd=remote) == git(['rev-parse', tag], cwd=remote) == git(['rev-parse', 'HEAD'])
        assert git(['rev-parse', 'prod'], cwd=remote) == git(['rev-parse', '1.0.0'])
    else:
        assert git(['ls-remote', '--refs', 'origin']) == before


@pytest.mark.parametrize('mode', ['success', 'retry', 'partial', 'conflict', 'denied', 'unprotected', 'backport', 'older', 'upgrade', 'alias-failure', 'resume-alias'])
def test_image_publication(tmp_path, monkeypatch, mode):
    """exercise the shell script with a fake registry. live digest pulls remain a staging gate."""
    docker = tmp_path / 'docker'
    docker.write_text("""#!/bin/sh
set -eu
echo "$*" >> calls
case "$1" in
    login) cat >/dev/null ;;
    pull)
        if [ "$MODE" = denied ]; then echo denied >&2; exit 1; fi
        case "$MODE:$2" in
            resume-alias:*:1.2.3|resume-alias:*/core:1.2|backport:*:1|older:*:1|older:*:1.2|upgrade:*:1|upgrade:*:1.2) exit 0 ;;
        esac
        if [ "$MODE" != retry ] && [ "$MODE" != conflict ] && ! grep -q "^push $2$" calls; then
            echo "manifest unknown" >&2
            exit 1
        fi ;;
    push)
        if [ "$MODE" = alias-failure ] && [ "$2" = registry/project/server:1.2 ]; then exit 1; fi
        if [ "$MODE" = partial ] && [ "$2" = registry/project/server:1.2.3 ]; then exit 1; fi ;;
    image)
        case "$4" in
            *RepoDigests*) echo "${5%:*}@sha256:$(printf '%064d' 1)" ;;
            *version*) case "$MODE:$5" in
                backport:*|older:*:1) echo 1.10.0 ;;
                older:*:1.2) echo 1.2.10 ;;
                upgrade:*) echo 1.2.2 ;;
                *) echo 1.2.3 ;;
            esac ;;
            *revision*) if [ "$MODE" = conflict ]; then echo other; else echo abc; fi ;;
            *) exit 1 ;;
        esac ;;
    build|run|tag) ;;
    *) exit 1 ;;
esac
""")
    docker.chmod(0o700)
    monkeypatch.setenv('MODE', mode)
    monkeypatch.setenv('PATH', f'{tmp_path}:/usr/bin:/bin')
    monkeypatch.setenv('CI_COMMIT_REF_PROTECTED', 'false' if mode == 'unprotected' else 'true')
    monkeypatch.setenv('CI_COMMIT_TAG', '1.2.3')
    monkeypatch.setenv('CI_COMMIT_SHA', 'abc')
    monkeypatch.setenv('CI_REGISTRY', 'registry')
    monkeypatch.setenv('CI_REGISTRY_IMAGE', 'registry/project')
    monkeypatch.setenv('CI_REGISTRY_USER', 'runner')
    monkeypatch.setenv('CI_REGISTRY_PASSWORD', 'fixture')
    script = Path(deploy.__file__).with_name('publish_images.sh')
    result = subprocess.run(['/bin/sh', str(script)], cwd=tmp_path, check=False)  # noqa: S603 - fixed repository script and isolated fake docker client
    artifact = tmp_path / 'release.env'
    calls = (tmp_path / 'calls').read_text() if mode != 'unprotected' else ''
    if mode == 'resume-alias':
        assert result.returncode == 0
        assert artifact.exists()
        assert 'build ' not in calls
        assert [line for line in calls.splitlines() if line.startswith('push ')] == ['push registry/project/server:1.2', 'push registry/project/core:1', 'push registry/project/server:1']
    elif mode in {'success', 'retry', 'backport', 'older', 'upgrade'}:
        assert result.returncode == 0
        tags = {'retry': [], 'backport': ['1.2.3', '1.2'], 'older': ['1.2.3']}.get(mode, ['1.2.3', '1.2', '1'])
        assert [line for line in calls.splitlines() if line.startswith('push ')] == [f'push registry/project/{service}:{tag}' for tag in tags for service in ('core', 'server')]
        assert calls.count('build ') == (0 if mode == 'retry' else 2)
        for tag in tags[1:]:
            for service in ('core', 'server'):
                assert f'tag registry/project/{service}:1.2.3 registry/project/{service}:{tag}' in calls
        assert calls.count('--network none') == 2
        assert artifact.read_text().splitlines() == ['RELEASE_TAG=1.2.3', 'RELEASE_SHA=abc', f'CORE_IMAGE=registry/project/core@sha256:{1:064d}', f'SERVER_IMAGE=registry/project/server@sha256:{1:064d}']
    else:
        assert result.returncode != 0
        assert not artifact.exists()
        assert calls.count('push ') == {'partial': 2, 'alias-failure': 4}.get(mode, 0)
