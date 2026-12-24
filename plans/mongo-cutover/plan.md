# mongo-cutover

**canceled 2026-12-23**. keep FerretDB in production. the steps below are historical and should not be executed.

## goals

1. production bot running against MongoDB Community Edition (`mongo:8`); FerretDB and Postgres services removed from both compose files
2. update container established: `doom-bot.py migrate` mode + compose `update` service precedes `core` and `server` on every prod startup
3. migration history reset to an empty table; `system.version = '2.5.5'` is the hard baseline enforced at bot startup; `ready_migration_table` retired
4. FerretDB-specific workarounds removed from codebase; ferretdb-quirks skill archived
5. single-node replica set configured in both compose environments; `start_session()` / `start_transaction()` / `abort_transaction()` verified working - retires the database blocker on any future transactional work (the shelved nova-w4 banking phases were the original motivation)

## non-goals

- reactions schema migration (`dict[str, list[int]]` -> array of objects) - deferred
- MongoDB multi-document transactions in migration functions
- GuildConfigDocument sub-dict typing (separate cleanup)
- any nova-core workstream work

## constraints

- nova-w3 closed and archived; this constraint is satisfied
- prod is at commit `9c28769` (version 85.1) / schema `2.5.5`; old migration history is dropped, not ported
- monorepo layout: bot code is under `apps/bot/nova_core/`, the admin api under `apps/server/attu_server/`, shared repositories under `packages/shared-models/attu_models/`. every path below is repo-relative
- the admin api (`server` service, nova-w5) shares the same database as the bot; anything that moves the bot's connection has to move the server's with it
- single engineer; no push or deploy without explicit instruction
- `docker compose -f docker-compose.dev.yml run --rm tests` must pass at every phase merge; the `docker-compose.yml` symlink is absent, so `-f` is required

## accepted risks

one risk accepted going in: the prod FerretDB data export (mongodump) has never been tested end-to-end against a mongo:8 restore in this environment; phase 0 retires this before any code is written. second: `migrate.py` must call `init_database(url, name)` before `run_pending_migrations()` because `run_pending_migrations()` reads `config.config_repo` which is only set by `init_database()`; this pulls in the full repo wiring and, transitively, the pycord import chain from `nova_core.client.core`; pycord is installed in the image and safe to import, but the update container will create unused singleton objects - acceptable. phase 0 includes a spike to confirm this sequencing works before phase 1 implements it. third: the migration table is emptied rather than replayed, so `system.version` is the only thing standing between a mismatched database and a running bot; the phase 1 startup assertion is the entire safety net and is load-bearing.

---

### phase 0 - data round-trip (walking skeleton)

**scope:** no code changes. prove the data transfer works before touching the codebase.

- spin up a standalone `mongo:8` container locally with `--replSet rs0` and credentials matching what phase 2 will use (`MONGO_INITDB_ROOT_USERNAME` / `MONGO_INITDB_ROOT_PASSWORD`); initialize replica set via `mongosh --eval "rs.initiate({_id:'rs0',members:[{_id:0,host:'mongo:27017'}]})"`
- restore a representative backup into isolated dev FerretDB including `messages`. the web seed and `ferret-init` both exclude that collection, so a zero duplicate count on the seed cannot pass the gate
- run `mongodump` against dev FerretDB; `mongorestore` to local mongo:8
- use a temporary TOML derived from the fixture for offline checks. a venv client connecting through a mapped localhost port needs `directConnection=true&replicaSet=rs0&authSource=admin` when the member advertises `mongo:27017`. use an authorized controlled bot for the live check
- verify: bot reaches `on_ready`, all collections readable, no errors in logs
- start the admin api (`attu_server`) against the same url and hit `/health` - it uses the same `MongoStorage.connect()` path and is the second consumer this cutover has to carry
- spike: write a standalone script that calls `init_database(url, name)` then `run_pending_migrations()` against the local mongo:8; confirm it runs without error and exits cleanly
- spike: open a session via `AsyncMongoClient.start_session()`, perform a write, abort, assert write not visible - confirms replica set + session semantics work

**dod:**
- bot starts cleanly against mongo:8 restored data with no errors
- confirm extension registration offline, then verify command availability in the authorized test guild. the former /debug group is retired
- admin api answers `/health` against mongo:8 and one `/admin` route returns real guild data
- per-collection document count matches between FerretDB and mongo:8 (compare before and after restore)
- zero duplicate `message_id` rows in messages collection confirmed: `db.messages.aggregate([{$group:{_id:'$message_id',count:{$sum:1}}},{$match:{count:{$gt:1}}}])` returns empty
- `init_database()` -> `run_pending_migrations()` sequencing spike passes; approach documented
- session write-abort spike passes; `rs.status()` shows primary node healthy

**merge gate:** no code to merge; gate is documented evidence (log snippet + doc count table + rs.status() output) that bot started clean against mongo:8 replica set

---

### phase 1 - migration reset + update container

**scope:** rip out old migrations; establish the update container pattern. dev switches to mongo:8 this phase.

- `apps/bot/nova_core/client/migrations.py`: delete all migration functions and `ready_migration_table` (declared at line 20, appended at 93, read at 32); leave `load_migration_table = []` (line 18) empty; keep `run_pending_migrations()`, the `@migration` decorator, and `MigrationError` for future use
- `apps/bot/nova_core/__init__.py`: `__schema__` stays `'2.5.5'` (line 10)
- `apps/bot/nova_core/config.py`: remove both `run_pending_migrations()` call sites - the `stage='load'` one at lines 457-459 and the `stage='ready'` one at 529-531; remove the migration skip branch at 454-455 and the `web_mode`/`ingestor_mode` flags themselves (declared 299-300, also read at 489 and 526; vestigial once the migration calls are gone). add a startup assertion after DB connect: if `system.version != nova_core.__schema__`, log critical and refuse to start
- new `apps/bot/nova_core/client/migrate.py` (~30-40 lines): parse TOML via `tomllib` to extract DB url + name, call `init_database(url, name)` (sets `config.config_repo`), then `run_pending_migrations(stage='load')`, exit 0 on success / non-zero on failure; pycord is imported transitively but is safe (see accepted risks)
- `apps/bot/doom-bot.py`: add `migrate` as a valid mode alongside `bot` - the mode is read at line 33 and rejected at 35-36, both of which currently hardcode `bot` as the only option
- `docker-compose.dev.yml`: keep rseq and nofile settings. configure authenticated `mongo:8` with `--replSet rs0` and a private member key file readable by mongod. wait for authenticated connectivity before initiating, then wait for `db.hello().isWritablePrimary` before `mongo-init` exits. avoid waiting for a primary before initiation. make initialization safe on restart. add a profiled `update` service running `python doom-bot.py migrate` after successful initialization
- **dev has no `bot` service** - the bot runs from the venv there, so nothing in dev compose depends on `update`; it exists in dev purely so the container can be exercised before prod relies on it. the dev database url lives in `.secrets/attu-bot.toml` under `[database] url`, not in a compose env var, so repointing dev at mongo is a TOML edit
- `docker-compose.prod.yml`: same `mongo` + `mongo-init` additions, plus the `update` service wired as a real gate - **both** `core` and `server` get `depends_on: update: condition: service_completed_successfully`. the `server` service (admin api) is a second database consumer and is easy to miss
- **adding auth to the dev `mongo` service breaks the venv test path.** that service is what venv component runs talk to, unauthenticated, via `TEST_DB_URL=mongodb://localhost:27017/doombot`; `tests/conftest.py` rewrites the fixture toml's `[database] url` from it. once the service wants credentials, the documented url needs them too - update it in `README.md` (~line 156), `CLAUDE.md`'s sub-agent testing note, and `.claude/skills/docker-commands/SKILL.md` (~lines 19, 28), which all publish the bare form
- tests: update mocks to remove migration expectations from `on_load`/`on_ready`; add a test for the version-mismatch refusal

**dod:**
- `docker compose -f docker-compose.dev.yml run update` exits 0 against local mongo:8
- bot starts from the venv and reaches ready state without running any migration code
- a forced version mismatch (manually set `system.version` to `'0.0.0'`) makes the bot log critical and exit non-zero
- `web_mode` and `ingestor_mode` flags absent from `NovaConfig`; no references remain anywhere in `apps/` or `packages/`
- `migrate` accepted by `doom-bot.py`; an unknown mode still errors with a message naming both valid options
- `uv run python scripts/run_tests.py` passes from the venv against the now-authenticated dev mongo; this is the sanctioned command in `CLAUDE.md` and the one the auth change threatens
- `uv run ruff check .` clean; `docker compose -f docker-compose.dev.yml run --rm tests` passes

**merge gate:** phase 0 gate passed

---

### phase 2 - FerretDB workaround removal + code cleanup

**scope:** code-only cleanup; no schema changes. MongoDB Community Edition assumed on dev.

- `packages/shared-models/attu_models/repositories.py` `MessageRepository.init_indexes()` (line ~314): restore `unique=True` on the message_id index and delete the FerretDB accessexclusivelock comment explaining why it was dropped
- `apps/bot/nova_core/database/__init__.py` (line ~29): remove the FerretDB/DocumentDB RUM-index comment about non-concurrent index builds, and whatever guard it justifies
- retain `WikiViewRepository.delete_expired()` and its startup caller. `expires_at` is an integer Unix timestamp. TTL requires a separate BSON date migration and consumer changes
- `apps/bot/nova_core/eggs/repositories.py`: rewrite `get_user_egg_stats()` (line ~75) as a single aggregation pipeline; remove the `async for` streaming loop over the projection cursor
- drop the `weighted_total` field from `StarredMessageDocument` and remove the `_sync_totals()` pipeline branch that maintains it (`apps/bot/nova_core/starboard/repositories.py`, lines ~51 and ~65). it is read in more places than the original plan assumed - `apps/bot/nova_core/starboard/handlers.py` (constructor calls at ~507 and ~537, four log lines at ~659/721/755/788) and `apps/bot/nova_core/commands/stars.py` (~205, ~215) - so each read site computes it inline (`total_normal + total_super * 1.5`) at log time
- both compose files: remove the `ferret`, `postgres` and `ferret-init` services; dev `tests` service `TEST_DB_URL` (line ~86) repointed from `ferret:27017` to `mongo:27017`, and its `depends_on: ferret` to `mongo`
- **prod `server` service**: its `depends_on` names `ferret: condition: service_started`; removing ferret breaks the service outright. repoint it at `mongo` (plus the `update` gate added in phase 1)
- prod compose: add `mongo` + `mongo-init` with the same replica set config as dev, credentials via `.env` or the secrets file; remove the `postgres_data` volume declaration and add a `mongo_data` named volume for persistence
- `config/attu-bot.sample.toml` (line ~17): update the sample `[database] url` off `ferret:27017` and refresh the format comment above it
- `scripts/`: three files still name ferret. `ferret_init.sh` dies with the `ferret-init` service it backs; `restore.sh` and `migrate_server.zsh` each need a decision - port to `mongorestore` against mongo, or delete if superseded. the dev seed flow has to land somewhere, since phase 1 already moved dev onto mongo
- leave global skills and historical migration sources intact. track any future instruction changes separately
- `docs/to-do.md`: the open entry reads "`future idea` `very high effort` refactor out ferret and just use postgres + documentdb?" - this plan resolves that question a different way, so close it as done-by-mongo-cutover rather than editing it to claim completion of what it actually proposed

**dod:**
- `grep -ri "ferret" apps packages config scripts docker-compose.*.yml` returns nothing outside this plan dir
- wiki view expiration still removes expired rows and keeps active views with integer timestamps
- `get_user_egg_stats` is a single aggregation round-trip; confirmed via test
- `weighted_total` absent from `StarredMessageDocument` and from every read site listed in scope; `grep -rn weighted_total apps packages` returns nothing
- admin api still healthy with ferret gone: `server` comes up, `/health` passes, one `/admin` route returns real data
- `docker compose -f docker-compose.dev.yml run --rm tests` passes with the FerretDB services absent (tests hit `mongo:8`)
- `rs.status()` confirms a healthy primary in dev compose; the session write-abort round-trip succeeds
- `uv run ruff check .` and `uv run ruff format --check .` clean

**merge gate:** phase 1 merged to trunk

---

### phase 3 - prod cutover

**scope:** operational only; no code changes. runs after phases 1+2 are on trunk.

- `mongodump` from prod FerretDB (exec into the prod ferret container or use the weekly backup at the backup path)
- set up mongo credentials in prod `.env` (or docker secret) matching the auth env vars added to prod compose in phase 2
- `mongorestore` to prod `mongo:8` (started via the new compose service)
- update the prod secrets TOML `[database] url` to `mongodb://user:pass@mongo:27017/doombot?authSource=admin` - one file, read by both `core` and `server`
- deploy with `scripts/deploy.py --deploy`, the sanctioned tool (bump version, merge `trunk` into `prod`, rebuild, push); do not hand-run `git pull` + `docker compose up` in the prod worktree. dry-run it first with `--dry-run`, and note `--revert TAG` is the rollback path
- `update` service runs first, asserts `system.version == '2.5.5'`, exits 0
- `core` and `server` start behind it
- smoke test: `/ping` responds, `/debug version` reports the new build, admin api `/health` passes, logs clean

**dod:**
- `system.version` confirmed `'2.5.5'` in prod FerretDB before cutover begins (query prod DB directly)
- old prod compose file backed up before replacement
- prod bot online against MongoDB Community; no errors in the first 10 minutes of logs
- admin api online against the same database; `/health` passes post-cutover
- `rs.status()` confirms the prod replica set primary is healthy
- no ferret or postgres containers running
- retain the external `postgres_data` volume for rollback for at least 24 hours and until explicit authorization for deletion. verify `mongo_data` is present and non-empty
- backup task (`apps/bot/nova_core/tasks/db_backup.py`) verified against MongoDB Community on its next scheduled tick or triggered via `/fix`
- rollback rehearsed at least on paper: `scripts/deploy.py --revert <tag>` plus the retained `postgres_data` volume is the way back

**merge gate:** phases 1+2 merged to trunk

---

## status

| phase | status |
|---|---|
| 0 - data round-trip | canceled |
| 1 - migration reset + update container | canceled |
| 2 - FerretDB workaround removal + code cleanup | canceled |
| 3 - prod cutover | canceled |
