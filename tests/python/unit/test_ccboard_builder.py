# SPDX-License-Identifier: Apache-2.0
"""tests.python.unit.test_ccboard_builder | unit tests for the ccboard rule pipeline."""

from unittest.mock import patch

from attu_models import MessageAuthor, MessageContent, MessageDocument, MessageRefs
from nova_core.ccboard.builder import build_content, build_embeds
from nova_core.ccboard.documents import BoardEntryDocument
from nova_core.config import GuildCCBoard


# --- constants ---

guild_id = 1234567890
channel_id = 5555555555
message_id = 111000111000111000
reply_message_id = 222000222000222000
author_id = 573360359566737409
reply_author_id = 600000000000000000

jump_url = f'https://discord.com/channels/{guild_id}/{channel_id}/{message_id}'
reply_jump_url = f'https://discord.com/channels/{guild_id}/{channel_id}/{reply_message_id}'

positive_color_hex = '#EEDD20'
negative_color_hex = '#DD2020'
reply_color_int = 0x2B2D31


# --- fixtures ---


def make_msg(
    *,
    msg_id: int = message_id,
    chan_id: int = channel_id,
    g_id: int = guild_id,
    auth_id: int = author_id,
    auth_name: str = 'TestUser',
    auth_bot: bool = False,
    text: str = '',
    attachments: list[dict] | None = None,
    embeds: list[dict] | None = None,
    sticker_urls: list[str] | None = None,
    forwarded: bool = False,
    reply_to: int | None = None,
    poll_text: str | None = None,
    created_at: int = 1704067200,
) -> MessageDocument:
    return MessageDocument(
        message_id=msg_id,
        guild_id=g_id,
        channel_id=chan_id,
        author=MessageAuthor(id=auth_id, name=auth_name, bot=auth_bot),
        content=MessageContent(
            text=text,
            attachments=attachments or [],
            embeds=embeds or [],
            sticker_urls=sticker_urls or [],
            poll_text=poll_text,
            forwarded=forwarded,
        ),
        refs=MessageRefs(reply_to=reply_to),
        created_at=created_at,
    )


def make_entry(
    *,
    snapshot: MessageDocument | None = None,
    reply_snapshot: MessageDocument | None = None,
    net_points: int = 1,
    positive_points: int = 1,
) -> BoardEntryDocument:
    snap = snapshot or make_msg()
    return BoardEntryDocument(
        message_id=snap.message_id,
        channel_id=snap.channel_id,
        guild_id=snap.guild_id,
        author_id=snap.author.id,
        net_points=net_points,
        positive_points=positive_points,
        snapshot=snap,
        reply_snapshot=reply_snapshot,
    )


def make_config(**overrides) -> GuildCCBoard:
    defaults = {
        'enabled': True,
        'channel_id': 0,
        'emojis': {'⭐': 1},
        'super_bonus': 1,
        'threshold': 2,
        'points_label': 'stars',
        'positive_color': positive_color_hex,
        'negative_color': negative_color_hex,
    }
    defaults.update(overrides)
    return GuildCCBoard(**defaults)


# --- tests ---


def test_post_content_bolds_score_and_label_without_formatting_jump_url():
    entry = make_entry(net_points=5)
    assert build_content(entry, make_config(points_label='points')) == f'**5 points** | {jump_url}'
    assert build_content(entry, make_config(points_label='<:cc:123>')) == f'**5 <:cc:123>** | {jump_url}'


def test_text_only_message_uses_positive_color():
    snap = make_msg(text='hello world')
    entry = make_entry(snapshot=snap, net_points=4, positive_points=4)
    embeds = build_embeds(entry, make_config())
    assert len(embeds) == 1
    main = embeds[0]
    assert main.description == 'hello world'
    assert main.color is not None
    assert main.color.value == 0xEEDD20
    assert main.author.name == 'TestUser'
    assert main.author.url == jump_url


def test_genai_promotion_is_hidden_in_posts_and_quotes_without_changing_snapshots():
    promo = 'You can get premium perks for your server by purchasing GenAi Premium. More about premium `/boost info`'
    image = 'https://cdn.discordapp.com/attachments/123/456/bruh.jpg'
    post = make_msg(auth_id=974297735559806986, text=promo, attachments=[{'url': image, 'filename': 'bruh.jpg'}])
    quote = make_msg(msg_id=reply_message_id, auth_id=post.author.id, text=f'first\n{promo}\nlast')
    entry = make_entry(snapshot=post, reply_snapshot=quote)
    reply, main = build_embeds(entry, make_config())
    assert reply.description == 'first\nlast'
    assert main.description == '*sent an image*'
    assert main.image.url == image
    assert entry.snapshot.content.text == promo
    assert entry.reply_snapshot.content.text == f'first\n{promo}\nlast'


def test_genai_promotion_filter_requires_exact_line_and_original_author():
    promo = 'You can get premium perks for your server by purchasing GenAi Premium. More about premium `/boost info`'
    post = make_msg(auth_name='poof_', text=promo)
    quote = make_msg(msg_id=reply_message_id, auth_id=974297735559806986, text=f'quoted: {promo}')
    reply, main = build_embeds(make_entry(snapshot=post, reply_snapshot=quote), make_config())
    assert main.description == promo
    assert reply.description == quote.content.text


def test_zero_net_points_uses_negative_color():
    # spec: positive_color when net > 0, negative_color when net <= 0 (so 0 is negative)
    snap = make_msg(text='controversial')
    entry = make_entry(snapshot=snap, net_points=0, positive_points=2)
    embeds = build_embeds(entry, make_config())
    assert embeds[0].color is not None
    assert embeds[0].color.value == 0xDD2020


def test_negative_net_points_uses_negative_color():
    snap = make_msg(text='downvoted')
    entry = make_entry(snapshot=snap, net_points=-3, positive_points=0)
    embeds = build_embeds(entry, make_config())
    assert embeds[0].color is not None
    assert embeds[0].color.value == 0xDD2020


def test_single_image_attachment_sets_main_image_and_url():
    attachments = [{'filename': 'a.png', 'url': 'https://cdn.example/a.png', 'content_type': 'image/png', 'size': 100}]
    snap = make_msg(text='look', attachments=attachments)
    entry = make_entry(snapshot=snap)
    embeds = build_embeds(entry, make_config())
    assert len(embeds) == 1
    main = embeds[0]
    assert main.image.url == 'https://cdn.example/a.png'
    # multi-image gallery url-share fix: even single-image posts set url so a future
    # extra embed (e.g. from rule_link_previews) joins the same gallery
    assert main.url == jump_url


def test_multi_image_gallery_shares_jump_url_across_all_embeds():
    """regression test for the legacy starboard's broken multi-image rendering.

    discord groups embeds into a single connected gallery only when every embed
    shares the same `url`. the legacy starboard set image but not url on the
    main embed, so each extra image rendered as a disconnected block.
    """
    attachments = [
        {'filename': 'a.png', 'url': 'https://cdn.example/a.png', 'content_type': 'image/png', 'size': 100},
        {'filename': 'b.png', 'url': 'https://cdn.example/b.png', 'content_type': 'image/png', 'size': 100},
        {'filename': 'c.png', 'url': 'https://cdn.example/c.png', 'content_type': 'image/png', 'size': 100},
    ]
    snap = make_msg(text='gallery', attachments=attachments)
    entry = make_entry(snapshot=snap)
    embeds = build_embeds(entry, make_config())
    assert len(embeds) == 3
    # every embed in the gallery shares the same url so discord groups them visually
    assert all(e.url == jump_url for e in embeds), [e.url for e in embeds]
    # images should map in order: main, extra1, extra2
    image_urls = [e.image.url for e in embeds]
    assert image_urls == [
        'https://cdn.example/a.png',
        'https://cdn.example/b.png',
        'https://cdn.example/c.png',
    ]


def test_image_url_detected_by_extension_when_content_type_missing():
    # files uploaded without a content_type still fall through _is_image via the extension
    attachments = [{'filename': 'mystery.gif', 'url': 'https://cdn.example/mystery.gif', 'content_type': '', 'size': 100}]
    snap = make_msg(attachments=attachments)
    entry = make_entry(snapshot=snap)
    embeds = build_embeds(entry, make_config())
    assert embeds[0].image.url == 'https://cdn.example/mystery.gif'


def test_reply_context_prepends_reply_embed():
    reply_snap = make_msg(
        msg_id=reply_message_id,
        auth_id=reply_author_id,
        auth_name='OriginalAuthor',
        text='the original message',
    )
    snap = make_msg(text='replying!', reply_to=reply_message_id)
    entry = make_entry(snapshot=snap, reply_snapshot=reply_snap)
    embeds = build_embeds(entry, make_config())
    assert len(embeds) == 2
    # reply embed comes first
    reply_embed = embeds[0]
    assert reply_embed.color is not None
    assert reply_embed.color.value == reply_color_int
    assert reply_embed.author.name == 'replying to OriginalAuthor'
    assert reply_embed.author.url == reply_jump_url
    assert reply_embed.description == 'the original message'
    # main embed follows
    assert embeds[1].description == 'replying!'


def test_reply_context_with_image_attachment():
    reply_snap = make_msg(
        msg_id=reply_message_id,
        auth_name='ImagePoster',
        attachments=[{'filename': 'reply.png', 'url': 'https://cdn.example/reply.png', 'content_type': 'image/png', 'size': 100}],
    )
    snap = make_msg(text='cool pic', reply_to=reply_message_id)
    entry = make_entry(snapshot=snap, reply_snapshot=reply_snap)
    embeds = build_embeds(entry, make_config())
    assert embeds[0].image.url == 'https://cdn.example/reply.png'


def test_sticker_only_message():
    snap = make_msg(text='', sticker_urls=['https://cdn.example/sticker.png'])
    entry = make_entry(snapshot=snap)
    embeds = build_embeds(entry, make_config())
    assert len(embeds) == 1
    assert embeds[0].image.url == 'https://cdn.example/sticker.png'
    assert embeds[0].description == '*sticker*'


def test_sticker_with_text_keeps_text():
    snap = make_msg(text='check this sticker', sticker_urls=['https://cdn.example/sticker.png'])
    entry = make_entry(snapshot=snap)
    embeds = build_embeds(entry, make_config())
    assert embeds[0].description == 'check this sticker'
    assert embeds[0].image.url == 'https://cdn.example/sticker.png'


def test_audio_attachment_caption():
    attachments = [{'filename': 'voice-message.ogg', 'url': 'https://cdn.example/voice.ogg', 'content_type': 'audio/ogg', 'size': 5000}]
    snap = make_msg(text='', attachments=attachments)
    entry = make_entry(snapshot=snap)
    embeds = build_embeds(entry, make_config())
    assert len(embeds) == 1
    assert embeds[0].description == '*sent an audio file*'
    # voice memo has no usable preview image - py-cord returns None for unset .image
    assert getattr(embeds[0].image, 'url', None) is None


def test_forwarded_sets_footer():
    snap = make_msg(text='this was forwarded', forwarded=True)
    entry = make_entry(snapshot=snap)
    embeds = build_embeds(entry, make_config())
    assert embeds[0].footer.text == 'forwarded message'


def test_not_forwarded_no_footer():
    snap = make_msg(text='regular message', forwarded=False)
    entry = make_entry(snapshot=snap)
    embeds = build_embeds(entry, make_config())
    # py-cord returns None for an unset .footer; pin via to_dict() so the assertion
    # holds across both proxy and None representations
    assert 'footer' not in embeds[0].to_dict()


def test_link_preview_simple_merges_into_main():
    # a description-only stored embed merges into the main embed when text is empty
    snap = make_msg(text='', embeds=[{'description': 'preview text from a link'}])
    entry = make_entry(snapshot=snap)
    embeds = build_embeds(entry, make_config())
    assert len(embeds) == 1
    assert embeds[0].description == 'preview text from a link'


def test_stored_poll_result_replaces_blank_body_and_raw_fields():
    fields = {
        'poll_question_text': 'Which answer?',
        'victor_answer_votes': '7',
        'total_votes': '8',
        'victor_answer_id': '1',
        'victor_answer_text': '-1 somehow',
        'victor_answer_emoji_id': '123456789012345678',
        'victor_answer_emoji_name': 'Glorp',
    }
    stored = {'fields': [{'name': name, 'value': value, 'inline': False} for name, value in fields.items()]}
    snap = make_msg(auth_name='mr2112_', embeds=[stored], reply_to=reply_message_id)
    reply = make_msg(msg_id=reply_message_id, poll_text='📊 Which answer?\nFirst\nSecond')
    entry = make_entry(snapshot=snap, reply_snapshot=reply)
    quote, result = build_embeds(entry, make_config())
    assert quote.title == '📊 Which answer?'
    assert quote.description == 'First\nSecond'
    assert result.title == 'Winning answer'
    assert result.description == '<:Glorp:123456789012345678> -1 somehow\n*87.5% · 7 of 8 votes*'
    assert not result.fields
    assert result.author.url == jump_url
    assert entry.snapshot.content.embeds == [stored]


def test_poll_result_uses_display_name_and_handles_optional_winner_fields():
    fields = [
        {'name': 'poll_question_text', 'value': 'Pick one'},
        {'name': 'total_votes', 'value': '2'},
        {'name': 'victor_answer_votes', 'value': '1'},
    ]
    cfg = make_config(display_names={str(author_id): 'Former Member'})
    question = '**Pick one**\n'

    def render():
        snap = make_msg(embeds=[{'type': 'poll_result', 'fields': fields}])
        (result,) = build_embeds(make_entry(snapshot=snap), cfg)
        assert not result.fields
        assert result.author.name == 'Former Member'
        return result.description

    assert render() == question + '*No winning answer reported*'
    fields.append({'name': 'victor_answer_text', 'value': 'Yes'})
    assert render() == question + 'Yes\n*50% · 1 of 2 votes*'
    fields.append({'name': 'victor_answer_emoji_name', 'value': '✅'})
    assert render() == question + '✅ Yes\n*50% · 1 of 2 votes*'
    reply = make_msg(msg_id=reply_message_id, embeds=[{'fields': fields}])
    quote, main = build_embeds(make_entry(snapshot=make_msg(text='agreed'), reply_snapshot=reply), cfg)
    assert quote.description == render()
    assert main.description == 'agreed'
    fields[1]['value'] = '0'
    assert render() == question + '✅ Yes'


def test_empty_link_previews_are_skipped_without_losing_text_or_images():
    url = 'https://example.com/article'
    image = 'https://example.com/image.png'
    snap = make_msg(text=f'read {url}', embeds=[{'url': url}, {'color': 42, 'description': '  '}, {'thumbnail_url': image}])
    main, preview = build_embeds(make_entry(snapshot=snap), make_config())
    assert main.to_dict()['description'] == f'read {url}'
    assert preview.to_dict()['image']['url'] == image


def test_link_preview_rich_becomes_extra_embed():
    rich = {
        'title': 'Article Title',
        'description': 'a longer summary',
        'url': 'https://example.com/article',
        'author_name': 'Some Author',
        'fields': [{'name': 'Topic', 'value': 'discord bots', 'inline': True}],
    }
    snap = make_msg(text='check this article', embeds=[rich])
    entry = make_entry(snapshot=snap)
    embeds = build_embeds(entry, make_config())
    # main + extra (rich preview pushed to its own embed)
    assert len(embeds) == 2
    extra = embeds[1]
    assert extra.title == 'Article Title'
    assert extra.description == 'a longer summary'
    assert extra.author.name == 'Some Author'
    assert len(extra.fields) == 1


def test_gif_embed_uses_actual_gif_url_not_png_proxy():
    # tenor link previews come back with a video_url for the actual gif and an
    # image_url that points to discord's png preview proxy. we want the gif.
    stored = {
        'url': 'https://tenor.com/view/dancing-cat-gif-12345',
        'image_url': 'https://media.discordapp.net/external/abc/preview.png',
        'video_url': 'https://media.tenor.com/abc/dancing-cat.gif',
    }
    snap = make_msg(text='', embeds=[stored])
    entry = make_entry(snapshot=snap)
    embeds = build_embeds(entry, make_config())
    main = embeds[0]
    assert main.image.url == 'https://media.tenor.com/abc/dancing-cat.gif'
    # gif gets the gallery-share url too so it composes with any future extra embeds
    assert main.url == jump_url


def test_bot_reply_shows_bot_even_when_user_receives_credit():
    snapshot = make_msg(auth_name='BoardBot', auth_bot=True, reply_to=reply_message_id, text='response')
    target = make_msg(msg_id=reply_message_id, auth_id=reply_author_id, auth_name='Caller', text='request')
    entry = make_entry(snapshot=snapshot, reply_snapshot=target)
    entry.effective_author_id = reply_author_id

    with patch('nova_core.client.core.bot.get_user') as get_user:
        context, main = build_embeds(entry, make_config())
    get_user.assert_not_called()
    assert main.to_dict()['author'] == {'name': 'BoardBot', 'url': jump_url}
    assert context.to_dict()['author'] == {'name': 'replying to Caller', 'url': reply_jump_url}


def test_forwarded_legacy_reference_never_displays_a_reply():
    snapshot = make_msg(text='forwarded text', forwarded=True, reply_to=reply_message_id)
    entry = make_entry(snapshot=snapshot, reply_snapshot=make_msg(msg_id=reply_message_id, text='source'))
    (embed,) = build_embeds(entry, make_config())
    assert embed.description == 'forwarded text'
    assert embed.to_dict()['footer']['text'] == 'forwarded message'


def test_display_names_use_posting_ids_without_changing_snapshots_or_credit():
    snapshot = make_msg(auth_name='Deleted User', reply_to=reply_message_id, text='response')
    target = make_msg(msg_id=reply_message_id, auth_id=reply_author_id, auth_name='Deleted User', text='request')
    entry = make_entry(snapshot=snapshot, reply_snapshot=target)
    before = entry.model_dump()
    config = make_config(
        account_links={str(author_id): '999'},
        display_names={str(author_id): 'Original_', str(reply_author_id): 'Reply', '999': 'Primary'},
    )
    context, main = build_embeds(entry, config)
    assert main.to_dict()['author'] == {'name': 'Original_', 'url': jump_url}
    assert context.to_dict()['author'] == {'name': 'replying to Reply', 'url': reply_jump_url}
    assert entry.model_dump() == before
    assert build_embeds(entry, make_config())[1].author.name == 'Deleted User'


def test_textless_media_and_empty_messages_have_distinct_fallbacks():
    entry = make_entry(snapshot=make_msg(text='  ', embeds=[{'url': 'https://example.org'}]))
    assert build_embeds(entry, make_config())[0].description == '*idk, see original message*'
    assert build_embeds(entry, make_config(), has_files=True)[0].description == '*no content*'
    entry.snapshot.content.attachments = [{'url': 'https://example.org/photo.png'}]
    assert build_embeds(entry, make_config())[0].description == '*sent an image*'
    entry.snapshot.content.poll_text = 'pick one'
    assert build_embeds(entry, make_config())[0].description == 'pick one'


def test_quoted_video_is_never_used_as_an_image():
    reply = make_msg(msg_id=reply_message_id, attachments=[{'url': 'https://example.org/clip.mp4', 'content_type': 'video/mp4'}])
    entry = make_entry(snapshot=make_msg(text='hello'), reply_snapshot=reply)
    quote, main = build_embeds(entry, make_config(), has_files=True)
    assert quote.description == '*sent a video*'
    assert quote.author.url == reply_jump_url
    assert 'image' not in quote.to_dict()
    assert main.description == 'hello'


def test_tenor_preview_falls_back_to_thumbnail_instead_of_embedding_mp4_as_image():
    link = 'https://tenor.com/view/cat-gif-123'
    thumbnail = 'https://media.tenor.com/example/cat.png'
    for video in (None, 'https://media.tenor.com/example/cat.mp4'):
        stored = {'url': link, 'thumbnail_url': thumbnail, 'video_url': video}
        entry = make_entry(snapshot=make_msg(text=link, embeds=[stored]))
        (main,) = build_embeds(entry, make_config())
        assert main.to_dict()['image']['url'] == thumbnail
        assert main.description == link


def test_standalone_embed_preserves_board_header_and_copies_body():
    import discord

    from nova_core.client.messages import _serialize_embeds

    source = discord.Embed(title='Results', description='Round one', color=123, url='https://example.com/results')
    source.set_author(name='Original attribution')
    source.set_footer(text='source footer')
    source.set_thumbnail(url='https://example.com/thumb.png')
    source.set_image(url='https://example.com/full.png')
    source.add_field(name='First', value='One', inline=True)
    source.add_field(name='Second', value='Two', inline=False)
    snapshot = make_msg(auth_name='BoardBot', auth_bot=True, embeds=_serialize_embeds([source]))
    (main,) = build_embeds(make_entry(snapshot=snapshot), make_config())
    assert main.author.name == 'BoardBot'
    assert main.author.url == jump_url
    assert main.timestamp.timestamp() == snapshot.created_at
    assert main.color != source.color
    assert not main.title
    assert not main.footer
    assert main.description == '# Results\nRound one'
    assert main.url == source.url
    assert main.image.url == source.image.url
    assert main.thumbnail.url == source.thumbnail.url
    assert main.to_dict()['fields'] == source.to_dict()['fields']


def test_fields_only_need_no_placeholder_and_later_embeds_keep_their_content():
    stored = [{'footer_text': 'ignore'}, {'fields': [{'name': 'Result', 'value': '42'}]}, {'title': 'Next', 'footer_text': 'ignore'}]
    main, extra = build_embeds(make_entry(snapshot=make_msg(embeds=stored)), make_config())
    assert not main.description
    assert main.fields[0].value == '42'
    assert extra.title == 'Next'
    assert not extra.footer


def test_embed_heading_fits_description_limit():
    stored = {'title': 'Heading', 'description': 'a' * 4096}
    (main,) = build_embeds(make_entry(snapshot=make_msg(embeds=[stored])), make_config())
    assert main.description.startswith('# Heading\n')
    assert len(main.description) == 4096
    assert main.description.endswith('…')


def test_standalone_animated_embed_keeps_title_and_image():
    url = 'https://example.com/cat.gif'
    stored = {'title': 'Cat', 'image_url': url}
    (main,) = build_embeds(make_entry(snapshot=make_msg(embeds=[stored])), make_config())
    assert main.description == '# Cat'
    assert main.image.url == url
