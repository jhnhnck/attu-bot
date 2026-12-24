# attu-wiki

mediawiki api client for the attu wiki.

## attu_wiki.client

`packages/attu-wiki/attu_wiki/client.py`

attu_wiki.client | wiki client.

### `WikiClient`

facade over the mediawiki action and REST apis.

usage:
    wiki = WikiClient(endpoint='https://wiki.example.com', user_agent='MyBot/1.0')
    await wiki.authenticate(user, key)  # only needed for write ops
    results = await wiki.search.search('query', limit=5)
    text = await wiki.pages.get('Page Title')

#### `WikiClient.authenticate`

```python
async WikiClient.authenticate(self, user: str, key: str) -> None
```

log in to the wiki; required before any write/admin operations.

#### `WikiClient.close`

```python
async WikiClient.close(self) -> None
```

close the underlying http client.

## attu_wiki.auth

`packages/attu-wiki/attu_wiki/auth.py`

attu_wiki.auth | wiki authentication.

### `AuthApi`

handles mediawiki authentication and csrf token fetching.

#### `AuthApi.get_csrf`

```python
async AuthApi.get_csrf(self) -> str
```

fetch a csrf token for write operations.

#### `AuthApi.login`

```python
async AuthApi.login(self, user: str, key: str) -> None
```

log in with a bot username and password.

## attu_wiki.admin

`packages/attu-wiki/attu_wiki/admin.py`

attu_wiki.admin | wiki admin operations.

### `AdminApi`

handles privileged wiki operations that require authentication.

#### `AdminApi.block`

```python
async AdminApi.block(self, user: str, reason: str, max_retries: int=3) -> bool
```

block a user from the wiki; retries up to max_retries times on failure.

## attu_wiki.pages

`packages/attu-wiki/attu_wiki/pages.py`

attu_wiki.pages | wiki page operations.

### `PagesApi`

handles reading and writing wiki pages via the action api.

#### `PagesApi.get`

```python
async PagesApi.get(self, page_name: str) -> str
```

fetch the wikitext content of a page.

#### `PagesApi.edit`

```python
async PagesApi.edit(self, page_name: str, text: str, reason: str) -> None
```

overwrite a page with new wikitext content.

#### `PagesApi.get_summary`

```python
async PagesApi.get_summary(self, page_name: str) -> PageSummary | None
```

fetch the intro extract and thumbnail for a specific page; returns None if the page doesn't exist.

#### `PagesApi.get_random_summary`

```python
async PagesApi.get_random_summary(self, namespace: int=0) -> PageSummary
```

fetch the intro extract and thumbnail for a random page in the given namespace.

#### `PagesApi.get_with_revision`

```python
async PagesApi.get_with_revision(self, page_name: str) -> tuple[str, int, str, list[str]]
```

fetch wikitext along with the current revid, ISO timestamp, and page categories.

#### `PagesApi.get_all_pages`

```python
async PagesApi.get_all_pages(self, namespace: str='0') -> list[str]
```

fetch all page titles in the given namespace via allpages with pagination.

#### `PagesApi.get_recent_changes`

```python
async PagesApi.get_recent_changes(self, minutes: int=65, namespace: str='0') -> list[str]
```

fetch titles of pages changed in the last N minutes in the given namespace.

## attu_wiki.search

`packages/attu-wiki/attu_wiki/search.py`

attu_wiki.search | wiki search.

### `SearchApi`

handles wiki search and general site info via the REST and action apis.

#### `SearchApi.search`

```python
async SearchApi.search(self, query: str, limit: int) -> list[SearchResult]
```

search for wiki pages matching the query (full-text, title + body).

#### `SearchApi.search_title`

```python
async SearchApi.search_title(self, query: str, limit: int) -> list[SearchResult]
```

search for wiki pages by title only.

#### `SearchApi.site_info`

```python
async SearchApi.site_info(self) -> SiteInfo
```

fetch general site information.

## attu_wiki.models

`packages/attu-wiki/attu_wiki/models.py`

attu_wiki.models | wiki data models.

### `SearchResult`

a single result from the wiki REST search api.

### `SiteInfo`

general site info returned by mediawiki action=siteinfo.

#### `SiteInfo.page_url`

```python
SiteInfo.page_url(self, key: str) -> str
```

build a full URL to a page by its key.

### `PageThumbnail`

thumbnail image data returned by the pageimages prop.

### `PageSummary`

intro extract and optional thumbnail for a single page.
