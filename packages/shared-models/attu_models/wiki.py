# SPDX-License-Identifier: Apache-2.0
"""attu_models.wiki | public settings and private installation bindings."""

from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictBool


WIKIPEDIA = 'https://en.wikipedia.org/w/'


def _installation(value: str) -> str:
    import re

    if not re.fullmatch(r'https://[a-z0-9.-]+(?::[0-9]+)?(?:/[a-zA-Z0-9_-]+)*/?', value):
        raise ValueError('expected an HTTPS installation URL')
    return value.rstrip('/') + '/'


Installation = Annotated[str, AfterValidator(_installation)]


class WikiSettings(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)

    endpoint: Installation
    credentials: str | None = None
    activity_reactions: StrictBool = False
    update_year: StrictBool = False


class WikiBinding(BaseModel):
    endpoint: Installation
    guild_id: int = Field(gt=0)


def permitted(settings: WikiSettings, guild_id: int, bindings: dict[str, WikiBinding], *, primary: bool) -> bool:
    if settings.credentials is None:
        return not settings.activity_reactions and not settings.update_year and (settings.endpoint == WIKIPEDIA or any(b.guild_id == guild_id and b.endpoint == settings.endpoint for b in bindings.values()))
    binding = bindings.get(settings.credentials)
    return bool(primary and binding and binding.guild_id == guild_id and binding.endpoint == settings.endpoint and settings.endpoint != WIKIPEDIA)
