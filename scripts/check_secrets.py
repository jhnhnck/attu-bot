# SPDX-License-Identifier: Apache-2.0
"""scripts.check_secrets | check the GitLab secret detection report before publishing."""

import json
import sys
from pathlib import Path


# match only the exact extracts in the sample, local compose defaults and backup test
_DEV_AUTH = '${POSTGRES_USER:-doom_dev}:${POSTGRES_PASSWORD:-doom_dev}'
_ALLOWED_URLS = {
    ('config/attu-bot.sample.toml', 'mongodb', 'ferretdb:CHANGE_ME@ferret'),
    ('docker-compose.dev.yml', 'postgres', f'{_DEV_AUTH}@postgres'),
    ('docker-compose.dev.yml', 'mongodb', f'{_DEV_AUTH}@ferret'),
    ('tests/python/unit/test_task_db_backup.py', 'mongodb', 'private:secret@host'),
}


def _check_findings(result: dict) -> int:
    scan = result['scan']
    findings = result['vulnerabilities']
    if scan['status'] != 'success' or scan['type'] != 'secret_detection' or not isinstance(findings, list):
        sys.exit('secret scan incomplete or invalid, review the restricted report')
    blocked = 0
    for finding in findings:
        name = finding['name']
        filename = finding['location']['file']
        line = finding['location']['start_line']
        if not isinstance(name, str) or not isinstance(filename, str) or not isinstance(line, int):
            sys.exit('invalid secret finding metadata')
        scheme, _, authority = finding.get('raw_source_code_extract', '').partition('://')
        if name == 'Password in URL' and (filename, scheme, authority) in _ALLOWED_URLS:
            continue
        blocked += 1
        print(f'{filename!a}:{line!a} - {name!a}', file=sys.stderr)
    print(f'secret detection blocked {blocked} of {len(findings)} findings')
    return int(blocked > 0)


def check_report(path: Path) -> int:
    try:
        result = json.loads(path.read_bytes())
        return _check_findings(result)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise SystemExit('secret detection report missing or malformed') from None


if __name__ == '__main__':
    sys.exit(check_report(Path('gl-secret-detection-report.json')))
