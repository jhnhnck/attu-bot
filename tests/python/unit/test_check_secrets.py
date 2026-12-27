# SPDX-License-Identifier: Apache-2.0
"""tests.unit.test_check_secrets | release gate for secret detection reports."""

import json

import pytest
from check_secrets import check_report


def _finding(filename, scheme, authority):
    return {
        'name': 'Password in URL',
        'location': {'file': filename, 'start_line': 42},
        'raw_source_code_extract': f'{scheme}://{authority}',
    }


def _report(findings):
    return json.dumps({'scan': {'status': 'success', 'type': 'secret_detection'}, 'vulnerabilities': findings})


def test_known_examples(tmp_path):
    auth = '${POSTGRES_USER:-doom_dev}:${POSTGRES_PASSWORD:-doom_dev}'
    findings = [
        _finding('config/attu-bot.sample.toml', 'mongodb', 'ferretdb:CHANGE_ME@ferret'),
        _finding('docker-compose.dev.yml', 'postgres', f'{auth}@postgres'),
        _finding('docker-compose.dev.yml', 'mongodb', f'{auth}@ferret'),
        _finding('tests/python/unit/test_task_db_backup.py', 'mongodb', 'private:secret@host'),
    ]
    path = tmp_path / 'report.json'
    path.write_text(_report([]))
    assert check_report(path) == 0
    path.write_text(_report(findings))
    assert check_report(path) == 0


def test_unexpected_findings_block_without_printing_extracts(tmp_path, capsys):
    sample = 'config/attu-bot.sample.toml'
    known = _finding(sample, 'mongodb', 'ferretdb:CHANGE_ME@ferret')
    path = tmp_path / 'report.json'
    path.write_text(
        _report([
            known,
            _finding(sample, 'mongodb', 'ferretdb:changed-value@ferret'),
            _finding('production.toml', 'mongodb', 'ferretdb:CHANGE_ME@ferret'),
            {**known, 'name': 'Other rule'},
            {**known, 'raw_source_code_extract': ''},
        ])
    )
    assert check_report(path) == 1
    out, err = capsys.readouterr()
    assert 'blocked 4 of 5' in out
    assert 'production.toml' in err
    assert 'Password in URL' in err
    assert ':42' in err
    assert 'Other rule' in err
    assert 'changed-value' not in out + err
    assert 'CHANGE_ME' not in out + err


@pytest.mark.parametrize('content', [None, '{', '{}', _report(None), _report([{}]), _report([]).replace('success', 'failure')])
def test_missing_or_incomplete_report_blocks(tmp_path, content):
    path = tmp_path / 'report.json'
    if content is not None:
        path.write_text(content)
    with pytest.raises(SystemExit) as error:
        check_report(path)
    assert error.value.code
