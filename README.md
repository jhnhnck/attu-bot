# AttuBot

A Discord bot for the Attu Project that automates in-universe timekeeping, year-transition announcements, wiki management, and related server utilities.

## documentation

The [GitLab Wiki](/jhn/doom-bot/-/wikis/home) holds the project handbook and API reference. The `docs/` submodule pins a revision of Wiki `trunk`. Clone with `--recurse-submodules` or run this after pulling to check out the pinned pages with GitLab SSH access.

```sh
git submodule update --init -- docs
```

For edits, switch to `trunk` inside `docs/` and pull with `--ff-only` before making changes. Keep `home.md` and `_sidebar.md` in sync and update the static API reference when signatures change. Publish the Wiki commit before sharing the parent commit that updates the `docs/` pointer.

## features

- tracks in-universe time and automates year transitions: announcements, channel name updates, wiki edits
- retrieves year info and links to specific years in lore channels
- starboard and ccboard reaction boards, message backfill, and moderation logging
- egg collection game with rarity-based hatching, trading, and leaderboards
- reminders for in-universe dates
- FamilyEcho family tree links and family tree editor account linking
- admin API (attu_server) for config, feature toggles, and repair operations; talks to the bot over an HMAC-signed bridge

## commands

`/ping` is global. The list below describes the primary guild. Other guilds start with only `/ping`. In nova-admin, `feature on year_lookup` adds `/year check` to the selected secondary guild. Use `feature off year_lookup` to remove it. Gregorian guilds also get `/year search` with lookup enabled and `/remind` with real calendar dates. Playground uses Eastern time and local noon. Manual time controls and year links stay hidden.

The existing Attu wiki login stays bound to the primary guild. To enable read-only English Wikipedia in a secondary guild, select it in nova-admin and use `config set wiki {"endpoint":"https://en.wikipedia.org/w/"}`. This adds `/wiki lookup` and `/wiki random`. See [wiki access](/jhn/doom-bot/-/wikis/features/playground#wiki-access) for session and reset behavior.

With CCBoard enabled, secondary guilds also get `/stars random`, `/stars lost`, `/stars blame` and `/stars leaderboard`. The primary guild reserves `/stars find`, color, pong and version for administrators. Egg gameplay stays in the primary guild. Set `bot.emoji_guild_id` in startup TOML to select the shared host independently.

Use `profile list`, `profile preview playground` and `profile compare playground` in nova-admin to check the [community wording](/jhn/doom-bot/-/wikis/features/playground#commands-and-personality). The existing guild config endpoint exposes `profiles` for inspection and accepts patches to `profile` and `messages.<key>`. A null message resets that key.

### users

- **/ping** checks if the bot is online

- **/year**: utilities related to current, past, or future years
  - **/year check [year]**: prints year info (start date, end date, duration); defaults to next year if omitted
  - **/year link \<year\> [channel]**: links to the specified year in a lore channel; defaults to #lore-news
  - **/year search \<year\>**: prints a search query for timelining

- **/wiki**: wiki lookup
  - **/wiki random**: gets a random page from the wiki
  - **/wiki lookup \<query\>**: searches the wiki for relevant pages

- **/remind**: reminders for in-universe (Haracalnde) dates
  - **/remind add**: sets a reminder for a date
  - **/remind list**: views your active reminders
  - **/remind cancel**: cancels an active reminder

- **/egg**: collects an egg
- **/eggs**: egg collection game
  - **/eggs hatch**: hatches your next ready egg
  - **/eggs view**: views your egg collection thread
  - **/eggs give \<user\> [rarity]**: gives one of your eggs to another user
  - **/eggs progress**: views your collection progress by rarity with progress bars
  - **/eggs leaderboard hatched**: top collectors by total hatched
  - **/eggs leaderboard collected**: top collectors by most complete set

- **/stars**: starboard browsing and leaderboards
  - **/stars random**: shows a random message with a CCBoard post (legacy Starboard uses 2 or more stars)
  - **/stars lost**: shows a random tracked message without a CCBoard post (legacy Starboard uses exactly 1 star)
  - **/stars find \<message_link\>** returns the board link, reconciles votes across known copies and queues a refresh (primary admin only)
  - **/stars blame \<message_link\>** privately lists tracked CCBoard reactions by value, with source links, voters and tracked times
  - **/stars leaderboard most-stars**: top users by total stars received
  - **/stars leaderboard most-starred**: top users by number of messages on the starboard
  - **/stars leaderboard most-given**: top users by total stars given
  - **/stars leaderboard top-messages**: top 10 messages by net points when CCBoard is enabled

- **/link family**: FamilyEcho family trees
  - **/link family list**: lists all registered family trees
  - **/link family view**: gets a temporary FamilyEcho viewer link for a registered family
  - **/link family set**: registers a family tree from an existing message link
  - **/link family upload**: registers a family tree by uploading the file directly

### admin

- **/pong** checks bot responsiveness and schedules a reply
- **/version** shows the version and container build time
- **/color** shows the current bot theme color

- **/time**: controls passage of in-universe time (admin only; see [timekeeping](/jhn/doom-bot/-/wikis/features/timekeeping))
  - **/time advance**: manually advances to the next year, ignoring all checks
  - **/time pause**: pauses the passage of time
  - **/time resume**: resumes the passage of time
  - **/time dilate \<days\>**: adjusts the year length

- **/marker**: manages year marker messages (admin only)
  - **/marker save \<year\> \<link\> [force]**: updates a marker to point to a different message
  - **/marker set \<year\> \<snowflake\>**: sets the marker timestamp for when a specific year starts
  - **/marker clear \<year\> \<channel\>**: removes a marker for a specific channel and year

- **/wiki block \<user\> \<reason\>**: blocks a user from the wiki (admin only)

- **/query**: message searches (admin only)
  - **/query pins \<channel\>**: finds all "pinned a message" system messages in a channel

### admin api

repair and diagnostic operations are no longer slash commands. they live on attu_server's api-key protected `/admin` routes, which call the bot over the bridge:

| area | routes |
|---|---|
| guilds | list guilds, channels, roles; read and patch per-guild config keys; enable or disable features |
| reload | guild, theme, or system reload signals |
| ops | retention inventory (`POST /api/admin/ops/{slug}/retention`), guild permission audit (`POST /api/admin/ops/{slug}/permissions`), message backfill (channel or guild), [ccboard conversion](/jhn/doom-bot/-/wikis/features/ccboard#starboard-cutover) (`POST /api/admin/ops/{slug}/ccboard/convert`, `POST /api/admin/ops/{slug}/ccboard/regen-linked` and `POST /api/admin/ops/{slug}/ccboard/status`), background recovery (`POST /api/admin/ops/{slug}/ccboard/recover`), duplicate preview and confirmed removal (`GET` and `POST /api/admin/ops/{slug}/ccboard/duplicates`), live queue counts via `ccboard backlog [--json]` (`GET /api/admin/ops/{slug}/ccboard/backlog`), ccboard regen/purge/cleanup/recount, logo and emoji-sync and year-links triggers, version/scheduler/year-stats/epoch info, message inspection |

Production Compose publishes the API at `http://127.0.1.6:8080` on the host. Use that address as the local forwarding target.

`scripts/nova_admin.py` is an interactive REPL over those routes (`guild`, `config`, `profile`, `feature`, `reload`, `backfill`, `ccboard`, `trigger`, `info`, `inspect`, `playground`). `scripts/bridge_curl.py` signs raw bridge calls for manual use.

Use `guild list` to find the exact slug. If channel or role lookup fails during selection, use `guild use <slug> --no-cache` to skip both lookups and clear the previous guild's cached lists. You can then run `config list epoch`, `info epoch` and `info year-stats`. Run `guild refresh` to load channels and roles when available. If Pycord encounters an unsupported channel type, the bot falls back to the available guild's cached channels and still requests active threads.

Run `guild permissions` after selecting a guild to check the bot's current access. Add `--json` for every check, including passes. Missing permissions and unknown results both block readiness. A preview replaces the audit targets for that request only. It does not save settings, read message content or send test messages.

From the repository root, use this batch in nova-admin to preview Playground.

```text
guild use jhns-playground --no-cache
guild permissions --preview tests/fixtures/playground-permissions.json
```

Preview files require a matching `guild_slug` or string `guild_id`. See [the example](tests/fixtures/playground-permissions.json) and [permission checks](/jhn/doom-bot/-/wikis/features/playground#permission-checks) for coverage and limits.

For the initial Playground setup, read the [opening checklist](/jhn/doom-bot/-/wikis/features/playground#opening-batch) before entering `playground open` in nova-admin. This command changes the selected community after confirmation. Use the same release for the CLI, server and bot.

Use `guild retention` to preview the secondary guild's 30/90-day policy. It returns counts without deleting anything. Expiry defaults to `indefinite`. Review [retention and safeguards](/jhn/doom-bot/-/wikis/features/playground#retention-and-safeguards) before enabling it. The primary guild always keeps indefinite retention.

Use `inspect message <discord-message-link>` for a summary. Append `--json` to print the full inspection API response, including untruncated message text, embed data, attachment URLs and reaction counts.

Ctrl+Backspace deletes the previous word. Use Ctrl+W if your terminal sends the same key code for Backspace and Ctrl+Backspace.

Ctrl+C at the prompt exits. During a command it stops the local wait and returns to the prompt. Check server state before repeating a change because the original request may still finish. Pressing Enter on a blank line does nothing.

## setup

### configuration

1. copy `config/sample.env` to `.env` and fill in the postgres credentials (FerretDB runs on postgres until the mongo cutover)
2. copy `config/attu-bot.sample.toml` to `.secrets/attu-bot.toml` and fill in your values (bot token, wiki credentials, authorized guild IDs, etc.); the compose stack mounts both files into each container
3. runtime guild settings (epoch, channels, roles, theme) live in MongoDB and are updated through bot commands or the admin API

compose is split into `docker-compose.prod.yml` (bot, server, database) and `docker-compose.dev.yml` (database, dev seed, tests, standalone `mongo`); there is no default `docker-compose.yml`, so pass `-f` or add a gitignored symlink named `docker-compose.yml` pointing at the one you use

### docker (recommended)

```bash
git clone https://github.com/jhnhnck/attu-bot.git && cd attu-bot
mkdir -p .secrets
cp config/sample.env .env
cp config/attu-bot.sample.toml .secrets/attu-bot.toml
vim .env .secrets/attu-bot.toml
docker compose -f docker-compose.prod.yml up --build -d
docker compose -f docker-compose.prod.yml logs -f
```

### local development

uv workspace; member packages live under `apps/` and `packages/`.

```bash
uv sync
cp config/attu-bot.sample.toml .secrets/attu-bot.toml
uv run python apps/bot/doom-bot.py bot
```

## development

see [architecture](/jhn/doom-bot/-/wikis/architecture) for package layout and file roles; coding conventions and project rules live in [AGENTS.md](AGENTS.md).

Multi-phase plans live in `plans/<slug>/`. Completed plans are under `plans/archived/`.

### worktrees

optional isolated work uses a branch in `.worktrees/<slug>/`. `scripts/dev-functions.zsh` holds the two helpers that close one out; source it from your shell rc:

| command | effect |
|---|---|
| `plan-merge <slug>` | fast-forward the branch into trunk, remove the worktree, delete the branch |
| `plan-remove <slug>` | drop the worktree and branch without merging (abandoned or superseded) |

`<slug>` is the worktree directory name. both resolve the branch by trying `phase/<slug>`, then `worktree-<slug>`, then the bare slug, so either naming works. run them from trunk in the main checkout; `plan-merge` refuses to run while the shell is on the branch it is merging.

### tagged images and manual rollout

GitLab runs the dev Compose tests for branches, merge requests and tags. Use an isolated Docker-in-Docker runner tagged `docker` with an amd64 daemon, as in nova-discord. Enable the GitLab Container Registry and protect release tags so only release operators can create them. GitLab publishes images after verification for protected numeric tags on push or when you start a pipeline from the GitLab UI. Unprotected tags run tests only. Use GitLab's built-in registry credentials in CI. Keep production secrets off the runner.

From a clean trunk checkout with release tags fetched, preview and then publish a patch with these commands. Both `patch` and `minor` read `~/.attu-epoch.toml`. When the Attu year advances, either starts the new year at `YEAR.0.0`. Within the same year, `patch` increments the patch number and `minor` starts the next minor line.

```sh
git fetch origin --tags
uv run python scripts/deploy.py patch --release --dry-run
uv run python scripts/deploy.py patch --release
```

The script bumps the version, updates `uv.lock` and atomically pushes trunk and the tag without running local tests. GitLab skips the duplicate trunk push pipeline for the generated `chore(deploy): release X.Y.Z` title. The tag pipeline runs the full suite before publishing images. The script leaves the prod branch and running services alone. If the push is interrupted, inspect origin and use the printed retry command. A failed tag pipeline leaves the tag in Git. Retry transient failures on that tag or commit a fix and cut a new version.

To rerun publication, open **Build > Pipelines > New pipeline** and select the protected numeric tag, for example `91.2.3`. Selecting `trunk` runs verification only. The pipeline uses the CI configuration stored in the selected tag. For tags with the older push-only rule, including `91.0.0`, cut a new patch release containing the updated rule.

A push of a protected Git tag such as `91.2.3` runs one tag pipeline. The publish job builds each runtime image once. After both exact versions pass their checks, the job updates the Docker tags `91.2` and `91` on both repositories. These are registry aliases, so they create no additional Git tags or pipelines. A late patch on an older minor line can advance that line without moving the major tag backward. Keep the short tags mutable and restrict registry writes to trusted publishers.

Copy `docker-compose.release.yml` to the host once. Set the project registry path (without a service name) and version in the host's existing `.env`. Use the real registry path and a major with a successful publish job.

```dotenv
IMAGE_REPOSITORY=registry.example.com/jhn/doom-bot
RELEASE_TAG=91
```

Choose `91` for all 91.x updates, `91.2` for patches in that minor line or `91.2.3` for an exact release. The running services change only when you pull and recreate them. For exact digest pins, the optional `release.env` job artifact still works by adding `--env-file .env --env-file release.env` to each Compose command. Leave `CORE_IMAGE` and `SERVER_IMAGE` unset when following a tag.

Keep `.secrets/attu-bot.toml`, the backup directory, external `doom-bot_postgres_data` volume and TOML ownership (uid/gid 1000, mode 0660). Use a read-only registry login. Save the previous exact version and its matching config privately before rollout. Confirm database recovery is possible before a schema change.

With postgres and ferret running in the same Compose project, wait for publication to finish and pull both images. Registry updates across two repositories are sequential. Check that both revision labels show the same intended commit before recreating either service. If they differ, leave production running and retry the publish job or pull the previous exact version.

```sh
docker compose -f docker-compose.release.yml pull core server
docker compose -f docker-compose.release.yml config --images |
  grep -E '/(core|server)[:@]' |
  xargs docker image inspect --format '{{.RepoTags}} {{index .Config.Labels "org.opencontainers.image.revision"}}'
```

After checking the revisions, run

```sh
docker compose -f docker-compose.release.yml up -d --wait --no-build --no-deps core server
```

Check core readiness and server health before recording the deployed version. For rollback, restore the previous exact tag and matching config, then repeat the commands after verifying schema compatibility. An image rollback cannot undo a database migration. Keep the legacy deployment available until the first staging pull and rollback succeed.

### legacy worktree deployment

Run `uv run python scripts/deploy.py patch --deploy` from the deploy host's `trunk` checkout. The `prod` worktree at `/srv/services/doom-bot` must share the same Git repository. The script checks both branches against `origin`, including on dry runs. If either branch is stale, fetch and reconcile the history before retrying.

A bump without `--deploy` prepares the release locally. Resume with `uv run python scripts/deploy.py --deploy` while both branches still point to the exact release tag. After the health checks pass, both paths publish the tested commit to `trunk` and `prod` with the tag in one atomic push.

If publication fails, the script exits with an error and keeps the healthy deployment running. Check the reported remote refs and resolve any access or history issue. Use the printed Git command to retry publication without bumping the version or rebuilding containers. An interrupted push may already have reached the remote.

### tests

All three suites use the checked-in `tests/fixtures/test-attu-bot.toml`. Run them with an isolated database. The dev Compose tests service uses disposable FerretDB and skips the seed loader.

```sh
docker compose -f docker-compose.dev.yml run --build --rm --quiet-build tests
```

For a local venv run, start the dev MongoDB service if needed.

```sh
docker compose -f docker-compose.dev.yml up -d mongo
env -u ATTU_CONFIG_FILE TEST_DB_URL=mongodb://localhost:27017/doombot uv run python scripts/run_tests.py
```

Component tests read `TEST_DB_URL` directly. Integration tests read a temporary copy of the fixture with that URL. A real `ATTU_CONFIG_FILE` bypasses the rewrite. Leave it unset for tests. Both legacy deploy checks use dev Compose from different checkouts. The old prod Compose test profile mounts live configuration and is excluded from CI and the pull-only stack.

the dev-compose `mongo` service carries two workarounds the component suite depends on (a `GLIBC_TUNABLES` rseq override for newer host kernels and a raised `nofile` ulimit); see the comments on that service before changing it.

### linting

```bash
uv run ruff check .
uv run ruff format --check .
```

## credits

- progress bar emojis from [emoji.gg Progress Bar Pack](https://emoji.gg/pack/7783-progress-bar)

## license

Copyright (c) 2026 John Hancock, The Attu Project

This project is licensed under the Apache License, Version 2.0; see [LICENSE](LICENSE) for full text
