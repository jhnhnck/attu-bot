# SPDX-License-Identifier: Apache-2.0
"""nova_core.eggs.emojis | egg emoji rendering and discord upload helpers."""

import discord
import structlog

from nova_core.client.logo import svg_to_png


logger = structlog.stdlib.get_logger(__name__)


async def render_egg(rarity: str) -> bytes:
    """render the egg SVG for the given rarity to PNG bytes."""
    from pathlib import Path

    from nova_core.client.core import config

    svg_path = Path(config.paths.assets) / 'static' / 'emoji' / 'egg.svg'
    svg_text = svg_path.read_text()
    # swap the class on the root <g> element to select the correct color theme
    svg_text = svg_text.replace('class="common"', f'class="{rarity}"', 1)
    return await svg_to_png(svg_text, height=128, width=128)


_progress_segments = ['left_full', 'left_empty', 'none_full', 'none_empty', 'right_full', 'right_empty']


async def ensure_egg_emojis(guild: discord.Guild) -> dict[str, discord.Emoji]:
    """ensure all five rarity egg emojis exist on guild; create any that are missing.

    returns a mapping of rarity -> Emoji.
    """
    from nova_core.client.core import config

    existing = {e.name: e for e in guild.emojis}
    result: dict[str, discord.Emoji] = {}

    for rarity in config.hatch.rarities:
        key = f'{rarity}_egg'
        if key not in existing:
            logger.info(f'creating emoji {key} on guild {guild.id}')
            png = await render_egg(rarity)
            emoji = await guild.create_custom_emoji(name=key, image=png)
        else:
            emoji = existing[key]
            logger.debug(f'emoji {key} already exists on guild {guild.id}')

        result[rarity] = emoji

    return result


async def ensure_progress_emojis(guild: discord.Guild) -> dict[str, discord.Emoji]:
    """ensure all 6 progress bar emojis exist on guild; create any missing.

    returns mapping of segment_key -> Emoji.
    keys: left_full, left_empty, none_full, none_empty, right_full, right_empty.
    """
    from pathlib import Path

    from nova_core.client.core import config

    assets_dir = Path(config.paths.assets) / 'static' / 'emoji'
    existing = {e.name: e for e in guild.emojis}
    result: dict[str, discord.Emoji] = {}

    for segment in _progress_segments:
        name = f'progress_{segment}'
        if name not in existing:
            logger.info(f'creating emoji {name} on guild {guild.id}')
            png = (assets_dir / f'{name}.png').read_bytes()
            emoji = await guild.create_custom_emoji(name=name, image=png)
        else:
            emoji = existing[name]
            logger.debug(f'emoji {name} already exists on guild {guild.id}')

        result[segment] = emoji

    return result


def render_progress_bar(filled: int, total: int, segments: int = 10) -> str:
    """render a discord emoji progress bar string.

    segments = total bar width (1 left cap + middles + 1 right cap).
    falls back to unicode blocks if progress_emojis not configured.
    """
    from nova_core.client.core import config

    emojis = config.theme.progress_emojis
    middles = segments - 2
    units = min(round(filled / total * segments), segments) if total > 0 else 0

    def _seg(key: str) -> str:
        emoji_id = emojis.get(key)
        return f'<:pb:{emoji_id}>' if emoji_id else ('■' if 'full' in key else '□')

    left = _seg('left_full') if units >= 1 else _seg('left_empty')
    mids = [_seg('none_full') if units >= i + 2 else _seg('none_empty') for i in range(middles)]
    right = _seg('right_full') if units == segments else _seg('right_empty')
    return left + ''.join(mids) + right


async def sync_host(guild: discord.Guild) -> dict[str, list[str]]:
    import asyncio

    from nova_core.client.core import config

    egg_emojis, progress_emojis = await asyncio.gather(
        ensure_egg_emojis(guild),
        ensure_progress_emojis(guild),
    )
    config.theme.egg_emojis = {rarity: e.id for rarity, e in egg_emojis.items()}
    config.theme.progress_emojis = {segment: e.id for segment, e in progress_emojis.items()}
    await config.theme.save()

    logger.info(f'emoji synchronization complete egg={len(egg_emojis)} progress={len(progress_emojis)}')
    return {'egg_emojis': list(egg_emojis.keys()), 'progress_emojis': list(progress_emojis.keys())}
