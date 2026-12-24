# GitLab tests and tagged images

**2026-12-24 | planning only**. No pipeline, publication or deployment has run for this plan.

Start with phase 1 and stop there if Python will retire soon. The current deploy script still works and the test job can carry over to Rust with a different command. Phase 2 buys digest-pinned pulls. Only phase 3 removes the production checkout. Skip a second local image publishing path to avoid maintaining two builders.

## 1. Run the existing suites in GitLab (not started)

Borrow branch/MR deduplication, tag verification, pinned Docker runner images, per-job Compose projects and cleanup from `../nova-discord/.gitlab-ci.yml` and `../nova-discord/scripts/packaging/ci_verify.sh`. Its extension package publisher does not build our runtime images.

First confirm the project's `docker` runner can run Compose with an isolated daemon. Run `docker compose -p "doom-${CI_JOB_ID}" -f docker-compose.dev.yml run --build --rm tests` from a clean checkout without the Wiki, real TOML or production variables. Always tear down that project. Check fixed container names under concurrent jobs. Record cold build time including resvg.

Both deploy test passes use this dev file, once on trunk and once from the prod checkout after bumping. Keep both initially. The separate prod Compose test profile mounts real config. Exclude it from CI. Verify component tests use TEST_DB_URL and integration tests use the rewritten fixture TOML targeting the same disposable FerretDB/Postgres stack.

**Exit** Operator records a green pipeline with unit, component and integration counts, a failing test blocking downstream work, and cleanup after both. If Docker is unavailable, start with a locked Python unit job and record the two uncovered suites.

## 2. Publish a tested pair (not started, after 1)

Initially keep deploy.py's health-first atomic push. Its tag pipeline can publish images for later pulls only. Probe registry access with a disposable image and a read-only staging pull before enabling publication. Serialize releases, require protected numeric tags like `85.1.5` (no v), gate on verification and start with a manual opt-in.

Build `core` (bot Dockerfile target `doombox`, pass GIT_COMMIT) and `server` (server Dockerfile target `server`) from the same SHA. Smoke-test both offline. Publish versioned images under the project registry and record both digests and SHA together only after both pulls verify. Reject conflicting retries. Never promote a partial pair.

**Exit** Operator records both pulled digests and revision checks from an empty cache. A simulated second push failure leaves the previous pair selected.

## 3. Optional checkout-free host (not started, after 2)

Add a release-only deploy.py path that bumps, tests and pushes trunk plus tag without a prod worktree. CI builds before rollout. Keep prod as the last healthy revision, advancing it after operator confirmation. Test dry-run, retries and failure before changing the current deploy or revert paths.

Use an image-only prod Compose file with a release env file selecting both digests. Preserve TOML permissions, backups, bridge, loopback port, health checks and external Postgres volume. Keep FerretDB unchanged. Snapshot config on the host. Pull only core and server and recreate them without rebuilding or refreshing database images.

**Exit** Operator rehearses on isolated storage without Git, source, live Discord or production secrets. Prove pull, config readability, offline startup checks and rollback to the previous pair plus matching config. Gate incompatible schema changes on a tested recovery path. Separately authorize live rollout and Discord access, then verify bot readiness and server health before recording prod.

## Pre-mortem

- **High, integration** A tag arrives after today's restart. Test release-only mode with no prod checkout before switching the host.
- **High, operations** A real config can bypass fixture rewriting. Check both database destinations without logging secrets before running CI tests.
- **Medium, scope** If registry access or rollback rehearsal stalls, retain phase 1 and the existing deploy path.

Record implementation commits, landing, pipeline evidence and rollout separately. No new release mode is required for phase 1.
