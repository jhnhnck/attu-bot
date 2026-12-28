# SPDX-License-Identifier: Apache-2.0
"""tests.unit.test_ccboard_presentation | board link and attachment formatting."""

from datetime import UTC, datetime

from nova_core.ccboard.presentation import _hydrate_stored_embed, _is_image, _looks_like_image_url, _parse_color, _should_merge_stored_embed, parse_jump_url


guild, channel, message = 1, 2, 3
jump_url = 'https://discord.com/channels/1/2/3'


def test_parse_color_standard():
    assert _parse_color('#EEDD20') == 0xEEDD20


def test_parse_color_without_hash():
    assert _parse_color('EEDD20') == 0xEEDD20


def test_parse_jump_url_valid():
    result = parse_jump_url(jump_url)
    assert result == (guild, channel, message)


def test_parse_jump_url_invalid():
    assert parse_jump_url('https://example.com/not-a-jump-url') is None
    assert parse_jump_url('') is None


def test_is_image_true():
    assert _is_image({'url': 'https://cdn.example.com/img.png', 'content_type': 'image/png'})
    assert _is_image({'url': 'https://cdn.example.com/img.gif', 'content_type': 'image/gif'})


def test_is_image_false_no_url():
    assert not _is_image({'content_type': 'image/png'})


def test_is_image_false_non_image():
    assert not _is_image({'url': 'https://cdn.example.com/file.pdf', 'content_type': 'application/pdf'})


def test_is_image_false_empty_content_type():
    assert not _is_image({'url': 'https://cdn.example.com/file', 'content_type': ''})


def test_is_image_true_without_content_type_ext():
    assert _is_image({'url': 'https://cdn.example.com/file.png', 'content_type': ''})


def test_looks_like_image_url_false_without_ext():
    assert not _looks_like_image_url('https://cdn.example.com/file?size=1')


def test_should_merge_stored_embed_description_only():
    stored = {'description': 'preview', 'image_url': 'https://cdn.example.com/1.png'}
    assert _should_merge_stored_embed(stored)


def test_should_not_merge_when_title_present():
    stored = {'description': 'preview', 'title': 'Title'}
    assert not _should_merge_stored_embed(stored)


def test_hydrate_stored_embed_populates_all_fields():
    stored = {
        'title': 'Title',
        'description': 'desc',
        'url': 'https://example.com',
        'color': 0xFF00FF,
        'image_url': 'https://example.com/img.png',
        'fields': [{'name': 'Field', 'value': 'Value', 'inline': True}],
        'footer_text': 'Footer',
        'footer_icon_url': 'https://example.com/icon.png',
        'author_name': 'Author',
        'author_url': 'https://example.com/author',
        'author_icon_url': 'https://example.com/avatar.png',
        'timestamp': datetime.now(tz=UTC).isoformat(),
    }
    embed = _hydrate_stored_embed(stored)
    assert embed.title == 'Title'
    assert embed.description == 'desc'
    assert embed.url == 'https://example.com'
    assert embed.color.value == 0xFF00FF
    assert embed.image.url == 'https://example.com/img.png'
    assert embed.fields[0].name == 'Field'
    assert embed.footer.text == 'Footer'
    assert embed.author.name == 'Author'
