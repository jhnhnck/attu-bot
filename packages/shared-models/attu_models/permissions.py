# SPDX-License-Identifier: Apache-2.0
"""attu_models.permissions | read-only guild audit inputs."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field


Snowflake = Annotated[str, Field(pattern=r'^[1-9][0-9]{0,19}$')]


class PermissionTargets(BaseModel):
    """complete proposed operations for one guild, independent of stored settings."""

    model_config = ConfigDict(extra='forbid', strict=True)

    guild_id: Snowflake
    welcome: Snowflake | None = None
    logs: Snowflake | None = None
    announcements: Snowflake | None = None
    announcement_role: Snowflake | None = None
    year_vc: Snowflake | None = None
    markers: list[Snowflake] = Field(default_factory=list)
    search: list[Snowflake] = Field(default_factory=list)
    year_links: Snowflake | None = None
    activity: Snowflake | None = None
    eggs: Snowflake | None = None
    ccboard: Snowflake | None = None
    starboard: Snowflake | None = None
    bot_color: Snowflake | None = None
    emoji_host: bool = False
    rotate_icon: bool = False
    rotate_logo_emoji: bool = False
    excluded: list[Snowflake] = Field(default_factory=list)
