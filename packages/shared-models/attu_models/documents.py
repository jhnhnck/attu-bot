# SPDX-License-Identifier: Apache-2.0
"""attu_models.documents | pydantic models for MongoDB documents."""

from typing import Annotated, Literal, NotRequired, TypedDict
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictBool, TypeAdapter, field_validator, with_config

from attu_models.personalities import Messages, Profile
from attu_models.wiki import WikiSettings


_SnowflakeString = Annotated[str, Field(strict=True, pattern=r'^[1-9][0-9]{0,19}$')]


@with_config(ConfigDict(extra='forbid'))
class VoteOverride(TypedDict):
    emoji: Annotated[str, Field(strict=True, min_length=1)]
    is_super: NotRequired[StrictBool]


@with_config(ConfigDict(extra='forbid'))
class BoardOverride(TypedDict):
    expected_post_id: _SnowflakeString | None
    original_id: NotRequired[_SnowflakeString]
    merge_into: NotRequired[_SnowflakeString]
    reply_to: NotRequired[_SnowflakeString | None]
    post_id: NotRequired[_SnowflakeString | None]
    votes: NotRequired[Annotated[dict[_SnowflakeString, VoteOverride | None], Field(min_length=1)]]


def _check_overrides(overrides: dict[str, BoardOverride]) -> dict[str, BoardOverride]:
    for source, correction in overrides.items():
        if len(correction) == 1 or source in (correction.get('original_id'), correction.get('merge_into')):
            raise ValueError('expected a correction to the source entry')
        if 'merge_into' in correction and (len(correction) != 2 or 'merge_into' in overrides.get(correction['merge_into'], {})):
            raise ValueError('merge directly into a retained entry and apply corrections there')
    return overrides


BoardOverrides = Annotated[dict[_SnowflakeString, BoardOverride], AfterValidator(_check_overrides)]
_board_overrides = TypeAdapter(BoardOverrides)


def _direct_links(links: dict[str, str]) -> dict[str, str]:
    if links.keys() & set(links.values()):
        raise ValueError('each linked account must point directly to a primary account')
    return links


BoardDisplayNames = dict[_SnowflakeString, Annotated[str, Field(strict=True, min_length=1, max_length=80, pattern=r'^[^\r\n]*\S[^\r\n]*$')]]
_board_display_names = TypeAdapter(BoardDisplayNames)
AccountLinks = Annotated[dict[_SnowflakeString, _SnowflakeString], AfterValidator(_direct_links)]
_account_links = TypeAdapter(AccountLinks)
BoardExclusions = dict[_SnowflakeString, _SnowflakeString | None]
BoardBotIDs = list[_SnowflakeString]
StandaloneBotPosts = list[_SnowflakeString]
NegativeThreshold = Annotated[int, Field(strict=True, lt=0)] | None
_negative_threshold = TypeAdapter(NegativeThreshold)
_board_exclusions = TypeAdapter(BoardExclusions)
_standalone_bot_posts = TypeAdapter(StandaloneBotPosts)
_shared_credit_bots = TypeAdapter(BoardBotIDs)


class GregorianCalendar(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, frozen=True)

    timezone: str
    initial_year: int = Field(ge=1, le=9998)
    reminder_hour: int = Field(default=12, ge=0, le=23)

    @field_validator('timezone')
    @classmethod
    def validate_zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError('unknown calendar timezone') from None
        return value

    @property
    def zone(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


class MessageIntake(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)

    enabled: StrictBool
    excluded: list[_SnowflakeString]


class GuildConfigDocument(BaseModel):
    """MongoDB document for guild configuration."""

    model_config = ConfigDict(arbitrary_types_allowed=True, extra='ignore')

    guild_id: int
    channels: dict
    epoch: dict
    roles: dict
    users: dict
    starboard: dict = {}
    ccboard: dict = {}
    features: dict = {}
    gregorian: GregorianCalendar | None = None
    wiki: WikiSettings | None = None
    profile: Profile | None = None
    messages: Messages = Field(default_factory=dict)
    eggs: StrictBool | None = None
    rotate_icon: StrictBool | None = None
    rotate_logo_emoji: StrictBool | None = None
    intake: MessageIntake | None = None
    year_lookup: StrictBool | None = None
    retention: Literal['indefinite', '30/90'] = 'indefinite'

    @field_validator('ccboard')
    @classmethod
    def validate_ccboard(cls, value: dict) -> dict:
        if 'migration_overrides' in value:
            _board_overrides.validate_python(value['migration_overrides'])
        if 'display_names' in value:
            _board_display_names.validate_python(value['display_names'])
        if 'account_links' in value:
            _account_links.validate_python(value['account_links'])
        if 'negative_threshold' in value:
            _negative_threshold.validate_python(value['negative_threshold'])
        if 'migration_exclusions' in value:
            _board_exclusions.validate_python(value['migration_exclusions'])
        if 'shared_credit_bots' in value:
            _shared_credit_bots.validate_python(value['shared_credit_bots'])
        if 'standalone_bot_posts' in value:
            _standalone_bot_posts.validate_python(value['standalone_bot_posts'])
        return value


class ThemeDocument(BaseModel):
    """MongoDB document for theme configuration."""

    model_config = ConfigDict(extra='ignore')

    config_type: Literal['theme'] = 'theme'
    rotation: float
    max_rate: float
    bot_color: str
    guild_color: str
    logo_rings: str = '#000000'
    logo_planet: str = '#000000'
    saturation: float = 1.0
    lightness: float = 0.5
    egg_emojis: dict[str, int] = {}
    progress_emojis: dict[str, int] = {}
    ui_emojis: dict[str, int] = {}


class SystemConfigDocument(BaseModel):
    """MongoDB document for system configuration."""

    model_config = ConfigDict(extra='ignore')

    config_type: Literal['system'] = 'system'
    version: str
    error_log: list[int]  # [guild_id, channel_id]
    error_hook: str
    primary_guild: int


class YearMarkerDocument(BaseModel):
    """MongoDB document for year markers."""

    model_config = ConfigDict(extra='ignore')

    guild: int
    channel: int
    message: int
    year: int
    exact: bool = False
    wiki_page: bool = False


class YearDocument(BaseModel):
    """MongoDB document for year records."""

    model_config = ConfigDict(extra='ignore')

    guild: int
    year: int
    start_time: int
    end_time: int = 0
    duration: int = 0
    notes: str = ''


class MessageAuthor(BaseModel):
    """author info snapshot embedded in a MessageDocument."""

    model_config = ConfigDict(extra='ignore')

    id: int
    name: str
    bot: bool = False


class MessageContent(BaseModel):
    """message body and media embedded in a MessageDocument."""

    model_config = ConfigDict(extra='ignore')

    text: str = ''
    attachments: list[dict] = []  # [{filename, url, content_type, size, saved_path}]
    embeds: list[dict] = []
    sticker_ids: list[int] = []
    sticker_urls: list[str] = []  # resolved cdn urls for attached stickers
    poll_text: str | None = None  # human-readable poll serialization (question, options, results)
    forwarded: bool = False  # true when content was extracted from message.snapshots


class MessageRefs(BaseModel):
    """cross-references to other messages embedded in a MessageDocument."""

    model_config = ConfigDict(extra='ignore')

    reply_to: int | None = None  # reply-to message id (was: reference_id)
    starboard_post: int | None = None  # linked starboard post id (was: starboard_reference_id)


class MessageDocument(BaseModel):
    """MongoDB document for a stored Discord message."""

    model_config = ConfigDict(extra='ignore')

    message_id: int
    guild_id: int
    channel_id: int  # thread id if in a thread
    parent_channel_id: int | None = None  # set only when channel_id is a thread
    author: MessageAuthor
    content: MessageContent = MessageContent()
    refs: MessageRefs = MessageRefs()
    pinned: bool = False
    public: bool = True  # readable by @everyone
    created_at: int  # unix timestamp
    edited_at: int | None = None
    deleted: bool = False
    deleted_at: int | None = None
