# SPDX-License-Identifier: Apache-2.0
"""attu_models.personalities | validated community message templates."""

import tomllib
from pathlib import Path
from string import Formatter
from typing import Annotated, Literal

from pydantic import AfterValidator


Profile = Literal['default', 'attu', 'playground']
_FIELDS = {
    'welcome': ('user',),
    'unavailable': (),
    'denied': (),
    'failure': (),
    'wave': (),
    'heart': (),
    'streak3': ('user',),
    'streak5': ('user',),
    'streak11': ('user',),
    'new_year': ('role', 'year'),
}
_UI = {'wave': 'tieteran_wave', 'denied': 'rockball', 'failure': 'rockball_player'}


def validate_messages(values: dict[str, str]) -> dict[str, str]:
    for key, value in values.items():
        if key not in _FIELDS or not value.strip() or len(value) > 1000 or '@' in value:
            raise ValueError('invalid message key, length or mention')
        fields = []
        for _, field, spec, conversion in Formatter().parse(value):
            if field is not None:
                if spec or conversion:
                    raise ValueError('formatting directives are disabled')
                fields.append(field)
        if sorted(fields) != sorted(_FIELDS[key]) and not (key in _UI and fields == [_UI[key]]):
            raise ValueError('incorrect message placeholders')
    return values


Messages = Annotated[dict[str, str], AfterValidator(validate_messages)]


def _load(name: str) -> dict[str, str]:
    path = Path(__file__).resolve().parents[3] / 'config' / 'personalities' / f'{name}.toml'
    with path.open('rb') as source:
        return validate_messages(tomllib.load(source))


PROFILES = {name: _load(name) for name in ('default', 'attu', 'playground')}
if PROFILES['default'].keys() != _FIELDS.keys():
    raise ValueError('incomplete default profile')


def templates(profile: Profile, overrides: Messages) -> dict[str, str]:
    return PROFILES['default'] | PROFILES[profile] | overrides
