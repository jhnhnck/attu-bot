# SPDX-License-Identifier: Apache-2.0
"""attu_wiki.client | wiki client."""

from collections.abc import Callable
from urllib.parse import parse_qs

import httpx
import structlog

from attu_wiki.admin import AdminApi
from attu_wiki.auth import AuthApi
from attu_wiki.pages import PagesApi
from attu_wiki.search import SearchApi


logger = structlog.stdlib.get_logger(__name__)


class WikiClient:
    """
    facade over the mediawiki action and REST apis.

    usage:
        wiki = WikiClient(endpoint='https://wiki.example.com', user_agent='MyBot/1.0')
        await wiki.authenticate(user, key)  # only needed for write ops
        results = await wiki.search.search('query', limit=5)
        text = await wiki.pages.get('Page Title')
    """

    def __init__(self, endpoint: str, user_agent: str, *, current: Callable[[], bool] | None = None, writable: bool = True):
        self.endpoint = endpoint.rstrip('/') + '/'

        async def guard(request: httpx.Request) -> None:
            if current and not current():
                raise PermissionError('wiki session retired')
            if request.url.copy_with(query=None) not in allowed:
                raise PermissionError('unexpected wiki destination')
            if request.method == 'GET':
                if request.url.params.get('meta') == 'tokens' and not writable:
                    raise PermissionError('anonymous wiki is read only')
                return
            action = parse_qs(request.content.decode()).get('action')
            if action != ['query'] and not (writable and (action == ['login'] or self._authenticated)):
                raise PermissionError('wiki write requires an authenticated session')

        allowed = {httpx.URL(self.endpoint + path) for path in ('api.php', 'rest.php/v1/search/page', 'rest.php/v1/search/title')}
        self._http = httpx.AsyncClient(
            base_url=self.endpoint,
            follow_redirects=False,
            event_hooks={'request': [guard]},
            headers={
                'User-Agent': user_agent,
            },
        )

        self.credentials: str | None = None
        self.writable = writable
        self._authenticated = False
        self._action = '/api.php'
        self._rest = '/rest.php/v1'

        self.auth = AuthApi(self._http, self._action)
        self.pages = PagesApi(self._http, self._action, self.auth)
        self.search = SearchApi(self._http, self._action, self._rest)
        self.admin = AdminApi(self._http, self._action, self.auth)

    async def authenticate(self, user: str, key: str) -> None:
        """log in to the wiki; required before any write/admin operations."""
        if not self.writable:
            raise PermissionError('anonymous wiki is read only')
        logger.debug('authenticating to wiki', user=user)
        self._authenticated = False
        await self.auth.login(user, key)
        self._authenticated = True
        logger.info('wiki authenticated', user=user)

    async def close(self) -> None:
        """close the underlying http client."""
        logger.debug('closing wiki http client')
        await self._http.aclose()
