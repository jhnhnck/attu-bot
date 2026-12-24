# SPDX-License-Identifier: Apache-2.0
"""tests.unit.test_scoped_wiki | two installations sharing one bot process."""

from unittest.mock import AsyncMock, MagicMock
from urllib.parse import parse_qs

import httpx
import pytest

from attu_models.wiki import WIKIPEDIA, WikiSettings
from nova_core.client import events
from nova_core.client.core import config
from nova_core.commands import wiki as commands
from nova_core.config import WikiProfile
from nova_core.tasks.nova_year import update_wiki_year
from nova_core.wiki import close_all, get_wiki, site


pytestmark = pytest.mark.unit
ATTU = 'https://attuproject.org/'


@pytest.fixture
async def sites(guild_pair, monkeypatch):
    first, second = guild_pair
    profile = WikiProfile(guild_id=first.id, user='Bot', key='fixture-key', endpoint=ATTU, page='Home')
    monkeypatch.setattr(config, 'wiki_profiles', {'attu': profile})
    second.wiki = WikiSettings(endpoint=WIKIPEDIA)
    yield first, second
    await close_all()


def _respond(request):
    attu = request.url.host == 'attuproject.org'
    if not attu:
        assert 'cookie' not in request.headers
        assert b'fixture-key' not in request.content
    name = 'Attu' if attu else 'Wikipedia'
    if request.url.path.endswith('/api.php'):
        form = parse_qs(request.content.decode())
        if request.url.params.get('meta') == 'tokens':
            assert attu
            return httpx.Response(200, json={'query': {'tokens': {'logintoken': 'lt', 'csrftoken': 'csrf'}}})
        if form.get('action') == ['login']:
            assert attu
            assert form['lgpassword'] == ['fixture-key']
            return httpx.Response(200, headers={'Set-Cookie': 'session=attu; Path=/'}, json={'login': {'result': 'Success'}})
        if form.get('action') == ['block']:
            assert attu
            assert request.headers['cookie'] == 'session=attu'
            return httpx.Response(200, json={'block': {'user': 'target'}})
        if form:
            assert form['action'] == ['query']
            return httpx.Response(200, json={'query': {'general': {'sitename': name, 'server': '//' + request.url.host, 'articlepath': '/wiki/$1'}}})
        title = request.url.params.get('titles', 'random')
        return httpx.Response(200, json={'query': {'pages': [{'pageid': 1, 'title': title, 'extract': name, 'thumbnail': {'source': f'https://{request.url.host}/pic', 'width': 30, 'height': 30}}]}})
    return httpx.Response(200, json={'pages': [{'title': word, 'key': word} for word in ('One', 'Two')]})


def _view_store(monkeypatch):
    repo = AsyncMock()
    docs = {}
    repo.upsert.side_effect = lambda doc: docs.update({doc.message_id: doc.model_copy(deep=True)})

    def move(doc, index):
        docs[doc.message_id].current_index = index
        return True

    repo.move.side_effect = move
    monkeypatch.setattr(commands, '_wiki_view_repo', repo)
    registered = {}
    monkeypatch.setattr(events.bot, 'add_view', lambda view, message_id: registered.update({message_id: view}))
    return repo, docs, registered


async def test_two_installations_and_restored_views(sites, respx_mock, monkeypatch, mock_ctx_factory):
    for root in (ATTU, WIKIPEDIA):
        for path in ('api.php', 'rest.php/v1/search/title', 'rest.php/v1/search/page'):
            if root != WIKIPEDIA or not path.endswith('/title'):
                respx_mock.route(url=root + path).mock(side_effect=_respond)
    repo, docs, registered = _view_store(monkeypatch)
    ctx = mock_ctx_factory(guild_id=111)
    ctx.author.guild_permissions.administrator = True
    await commands.wiki_block(ctx, 'target', 'test')
    for gid in (222, 111):
        ctx = mock_ctx_factory(guild_id=gid, channel_id=33, user_id=44)
        message = await ctx.interaction.original_response()
        message.id = gid + 1
        await commands.wiki_lookup(ctx, 'One')
        await commands.wiki_random(ctx)
        assert docs[message.id].endpoint == site(gid).endpoint
        assert registered[message.id]._current_embed.thumbnail.url.endswith('/pic')
    old = get_wiki(111)
    from attu_models.documents import GuildConfigDocument

    repo_config = AsyncMock()
    repo_config.get_guild.return_value = GuildConfigDocument(guild_id=111, channels={}, roles={}, epoch={}, users={})
    monkeypatch.setattr(config, 'config_repo', repo_config)
    assert await config.load_guild(111)
    assert old._http.is_closed
    assert not get_wiki(222)._http.is_closed
    await close_all()
    registered.clear()
    legacy = docs[112].model_copy(update={'endpoint': None, 'message_id': 900})
    repo.all_active.return_value = [legacy, *docs.values()]
    await events._restore_wiki_views()
    repo.delete.assert_awaited_once_with(900)
    assert set(registered) == {112, 223}
    for gid, host in ((111, 'attuproject.org'), (222, 'en.wikipedia.org')):
        view = registered[gid + 1]
        click = MagicMock(guild_id=gid, channel_id=33, message=MagicMock(id=gid + 1), user=MagicMock(id=44), response=AsyncMock(), edit_original_response=AsyncMock())
        assert await view.interaction_check(click)
        await view._next_callback(click)
        assert view._current_url == f'https://{host}/wiki/Two'
        assert docs[gid + 1].current_index == 1
        click.user.id = 45
        assert not await view.interaction_check(click)
        click.user.id = 44
        click.guild_id = 333
        assert not await view.interaction_check(click)
    sites[1].wiki = None
    click.guild_id = 222
    assert not await view.interaction_check(click)
    repo.delete.assert_awaited_with(223)


async def test_no_secondary_mutation_or_credential_reuse(sites, mock_ctx_factory, respx_mock):
    ctx = mock_ctx_factory(guild_id=222)
    ctx.author.guild_permissions.administrator = True
    await commands.wiki_block(ctx, 'target', 'test')
    await update_wiki_year(222, 2027)
    with pytest.raises(PermissionError):
        await get_wiki(222).authenticate('user', 'test')
    with pytest.raises(PermissionError):
        await get_wiki(222).pages.edit('Home', 'change', 'test')
    with pytest.raises(PermissionError):
        await get_wiki(222).admin.block('target', 'test')
    for endpoint in (ATTU, WIKIPEDIA, ATTU + 'w/'):
        sites[1].wiki = WikiSettings(endpoint=endpoint, credentials='attu', update_year=True)
        assert site(222) is None
        await update_wiki_year(222, 2027)
    sites[0].wiki = WikiSettings(endpoint=ATTU + 'w/', credentials='attu')
    assert site(111) is None
    assert not respx_mock.calls


async def test_redirect_and_rejected_login_stop_before_write(sites, respx_mock):
    client = get_wiki(111)
    respx_mock.get(ATTU + 'api.php').mock(return_value=httpx.Response(302, headers={'Location': WIKIPEDIA + 'api.php'}))
    with pytest.raises(httpx.HTTPStatusError):
        await client.authenticate('Bot', 'fixture-key')
    assert len(respx_mock.calls) == 1
    respx_mock.get(ATTU + 'api.php').mock(side_effect=_respond)
    respx_mock.post(ATTU + 'api.php').mock(return_value=httpx.Response(200, json={'login': {'result': 'Failed'}}))
    with pytest.raises(PermissionError):
        await update_wiki_year(111, 92)
    assert len(respx_mock.calls) == 3


async def test_activity_reaction_is_primary_only(sites):
    for guild in sites:
        guild.channels.activity = 42
        message = MagicMock(guild=guild, channel=MagicMock(id=42), content='[Bot] changed a page', add_reaction=AsyncMock())
        await events.on_message(message)
        if guild.id == 111:
            message.add_reaction.assert_awaited_once_with('💖')
        else:
            message.add_reaction.assert_not_awaited()


async def test_private_profiles_bound_to_installation_and_guild(sites, monkeypatch):
    first, _ = sites
    profile = {'endpoint': 'https://example.org/w/', 'user': 'Bot', 'page': 'Home', 'key': 'fixture-key', 'guild_id': 111}
    monkeypatch.setattr(config, '_raw', {'auth': {'wiki': {'user': 'Bot', 'key': 'fixture-key', 'page': 'Home', 'endpoint': ATTU}, 'wiki_profiles': {'alternate': profile}}})
    monkeypatch.setattr(config, 'wiki', None)
    config._load_wiki_profiles()
    first.wiki = WikiSettings(endpoint='https://example.org/w/', credentials='alternate')
    assert site(first.id) == first.wiki
    assert 'fixture-key' not in str(config.to_repr())
    first.wiki = WikiSettings(endpoint='https://example.org/', credentials='alternate')
    assert site(first.id) is None


async def test_revocation_during_login_prevents_the_write(sites, respx_mock):
    first, _ = sites
    client = get_wiki(first.id)
    respx_mock.get(ATTU + 'api.php').mock(side_effect=_respond)

    def revoke(request):
        first.wiki = WikiSettings(endpoint=WIKIPEDIA)
        return _respond(request)

    respx_mock.post(ATTU + 'api.php').mock(side_effect=revoke)
    await client.authenticate('Bot', 'fixture-key')
    with pytest.raises(PermissionError):
        await client.admin.block('target', 'reason')
    assert len(respx_mock.calls) == 2


async def test_no_primary_does_not_grant_legacy_wiki_access(sites, monkeypatch):
    monkeypatch.setattr(config, 'guild_entries', [])
    monkeypatch.setattr(config, 'wiki', None)
    monkeypatch.setattr(config, '_raw', {'auth': {'wiki': {'user': 'Bot', 'key': 'fixture-key', 'page': 'Home', 'endpoint': ATTU}}})
    config._load_wiki_profiles()
    assert not config.wiki_profiles
    assert site(111) is None
