# GitLab tests and tagged images

**2026-12-24 | local implementation on trunk from 6260514**. No pipeline, publication or deployment has run for this plan.

Start with phase 1 and stop there if Python will retire soon. The current deploy script still works and the test job can carry over to Rust with a different command. Phase 2 publishes rolling and exact tags with optional digest pins. Only phase 3 removes the production checkout. Skip a second local image publishing path to avoid maintaining two builders.

## 1. Run the existing suites in GitLab (in progress)

Borrow branch/MR deduplication, tag verification, pinned Docker runner images, per-job Compose projects and cleanup from `../nova-discord/.gitlab-ci.yml` and `../nova-discord/scripts/packaging/ci_verify.sh`. Its extension package publisher does not build our runtime images.

First confirm the project's `docker` runner can run Compose with an isolated daemon. Run `docker compose -p "doom-${CI_JOB_ID}" -f docker-compose.dev.yml run --build --rm tests` from a clean checkout without the Wiki, real TOML or production variables. Always tear down that project. Check fixed container names under concurrent jobs. Record cold build time including resvg.

Both deploy test passes use this dev file, once on trunk and once from the prod checkout after bumping. Keep both initially. The separate prod Compose test profile mounts real config. Exclude it from CI. Verify component tests use TEST_DB_URL and integration tests use the rewritten fixture TOML targeting the same disposable FerretDB/Postgres stack.

**Exit** Operator records a green pipeline with unit, component and integration counts, a failing test blocking downstream work, and cleanup after both. If Docker is unavailable, start with a locked Python unit job and record the two uncovered suites.

## 2. Publish a tested pair (in progress, publication gated on 1)

Initially keep deploy.py's health-first atomic push. Its tag pipeline can publish images for later pulls only. Probe registry access with a disposable image and a read-only staging pull before enabling publication. Serialize releases, require protected numeric tags like `85.1.5` (no v), gate on verification and publish automatically on a passing tag pipeline.

Build `core` (bot Dockerfile target `doombox`, pass GIT_COMMIT) and `server` (server Dockerfile target `server`) from the same SHA. Smoke-test both offline. Publish versioned images under the project registry and record both digests and SHA together only after both pulls verify. Reject conflicting retries. Never promote a partial pair.

**Exit** Operator records both pulled digests and revision checks from an empty cache. A simulated second push failure leaves the previous pair selected.

## 3. Optional checkout-free host (in progress, rollout gated on 2)

The release-only deploy.py path bumps and pushes trunk plus tag without a prod worktree. The tag pipeline tests before building images for rollout. Keep prod as the last healthy revision, advancing it after operator confirmation. Test dry-run, retries and failure before changing the current deploy or revert paths.

Use an image-only prod Compose file with a shared version in the existing host .env and optional release.env digest overrides. Preserve TOML permissions, backups, bridge, loopback port, health checks and external Postgres volume. Keep FerretDB unchanged. Snapshot config on the host. Pull only core and server and recreate them without rebuilding or refreshing database images.

**Exit** Operator rehearses on isolated storage without Git, source, live Discord or production secrets. Prove pull, config readability, offline startup checks and rollback to the previous pair plus matching config. Gate incompatible schema changes on a tested recovery path. Separately authorize live rollout and Discord access, then verify bot readiness and server health before recording prod.

## Pre-mortem

- **High, integration** A tag arrives after today's restart. Test release-only mode with no prod checkout before switching the host.
- **High, operations** A real config can bypass fixture rewriting. Check both database destinations without logging secrets before running CI tests.
- **Medium, scope** If registry access or rollback rehearsal stalls, retain phase 1 and the existing deploy path.

Record implementation commits, landing, pipeline evidence and rollout separately. No new release mode is required for phase 1.

## 2026-12-24 start

Implement all three local paths together for the requested tag-first workflow. Keep operator gates sequential. Automatic publication for protected numeric releases replaces the proposed manual publish job. Deployment stays manual. Baseline 1,581 passing local tests, existing Ruff debt including six findings in deploy.py. No live pipeline, push or deployment authorized.

## 2026-12-24 local verification

- 1. Clean archive without Wiki, .env or secrets, local test MongoDB and fixture TOML. All 1,372 unit, 199 component and 21 integration tests passed. CI YAML parsed and Compose validation passed. Automatic review blocked the isolated Docker run under the subagent restriction. Verify the actual FerretDB job, failure gate and cleanup in GitLab.
- 2. Shell syntax and fake registry tests passed for fresh publication, retry, conflict, denied access, unprotected refs and second push failure. Real image builds, registry access and fresh pulls remain unverified.
- 3. Bare Git remote tests passed without a prod worktree, including rejected push, failed tests and dry run. With synthetic environment values, rendered release services exactly matched prod after replacing builds with image references. Rehearse pull and rollback before adoption.
- Checklist. Local behavior, regression tests, docs, diff and touched formatting yes. New lint findings no. Existing 118 Ruff findings and three formatting failures remain. Bot config, command mocks, schema and admin API inapplicable. Operator verification and landing no. No production cutover yet.

## Rolling tags

One protected full Git tag triggers publication. Update the minor and major Docker tags after both full tags verify, serialized by the existing release resource group. Older jobs cannot move a newer line backward. Check both pulled revisions before restarting because registry writes are sequential. Staging must confirm alias updates, backports and retry after a partial push.

Local checks on 2026-12-24. Tests yes (1,597 passed including 11 simulated publication scenarios), shell syntax yes, Compose tag and digest selection yes, documentation and scope yes, touched lint and formatting yes. Workspace baseline unchanged. Bot configuration, migrations, API and command coverage inapplicable. Live registry verification no.

## Release verification on 2026-12-24

The tag pipeline owns verification for `--release`. The script updates the lockfile and pushes trunk and the tag atomically. Reserve the exact title `chore(deploy): release X.Y.Z` for this push. GitLab skips that trunk push by title alone. The legacy deploy path keeps both local tests.

Local verification on trunk passed with 1,413 unit, 202 component and 21 integration tests. Temporary Git remotes covered patch, minor, year rollover, rejected publication and lock failure. Offline YAML checks confirmed tag precedence, title matching and the publication dependency. Live pipeline counts, failure blocking and rollout remain operator checks.

## Manual tag pipelines on 2026-12-24

The operator saw only verification for 91.0.0, including a manual run after protecting tags. That revision only allowed push pipelines to publish. Allow GitLab UI pipelines on protected numeric tags as well. Keep the verification dependency and serialized publication. Use a new patch tag for the first live check.

Local checks passed for 72 source, protection and tag combinations on each workflow revision and all 70 deploy tests. Live publication and rollout remain unverified.
