# startup sequence

## goals

- no application command exists on discord until initialization is complete: `auto_sync_commands` is off and commands are synced after `login()` and before `connect()`
- every startup step that does not need the gateway cache runs before `bot.connect()`; `on_ready` retains only `config.on_ready()`, wiki view restore, the ready sentinel, and `_bot_initialized`
- the production ready path is covered end to end by integration tests running `test_mode=False`, asserting per layer rather than asserting no exception
- no startup step can raise into pycord's swallowing `on_error`: every step sits inside a guarded block that exits loudly
- `docs/architecture.md` gains a startup-sequence section precise enough that a reader can place a new startup step without reading the code

## non-goals

- no change to bot behavior once fully ready; this is ordering, failure surfacing, and documentation only
- not redesigning the three-stage config model; `on_init` -> `on_load` -> `on_ready` stay as concepts
- not revisiting `/ping` registration; it is settled and its explanatory comments must survive unchanged
- not redesigning the wiki client; adding an explicit httpx timeout is in scope, nothing more
- not adding an application id to the toml config; `login()` is required regardless because it creates the aiohttp session
- not adding CI; verification is the local suite via `scripts/run_tests.py`

## constraints

- pycord 2.x: `start()` is exactly `login()` + `connect()`; `login()` creates the aiohttp `ClientSession`, sets the token, and populates `bot.user`; `async with bot:` rebinds `_ready` and the loop to the running loop
- `config.on_ready()` reads the gateway cache via `bot.get_guild()` and its `stage='ready'` migrations carry a `# bot cache is populated by this point` assumption, so it stays post-connect
- `bot.application_id` is only populated at gateway READY; its single consumer is the invite-url log line
- component and integration suites need a reachable mongo and `TEST_DB_URL`
- discord interactions must be acknowledged within 3 seconds, so readiness checks must never be unbounded awaits
- single-author repo, no CI gate; prod ships via `scripts/deploy.py` merging trunk into prod
- rule: nothing pushed or deployed without explicit instruction

## accepted risks

the two premise risks that could invalidate phase 2 are probed in phase 0 rather than assumed: a `stage='load'` migration that reads the gateway cache would block the move, and a scheduler task that does work before parking on its gate would misbehave when started pre-connect. the loop-binding risk around `bot.wait_until_ready()` is retired by construction rather than by probe, because `async with bot:` recreates `_ready` inside the running loop. phase 1 is deliberately a pure refactor so the entry-point rewrite stays verifiable separately from the reordering, and phase 2's merge gate depends on the probe answering clean. one behavior change is accepted and intended: during a slow migration the bot is fully offline rather than online and broken, which is the point of the plan.

---

### phase 0 - observable production path

**scope:** add integration coverage that drives the real ready path with `test_mode=False` against real mongo and mocked discord, asserting per layer: load-stage migrations ran, feature repos are wired, scheduler tasks are registered, the bridge answers, the synced command set contains `/ping` and the extension commands, and the sentinel is written. replace `test_sync_commands_not_called_in_test_mode`, which currently asserts the divergence being removed. add stub assertions on command and event ingress that capture today's behavior, so phase 3 flips an assertion instead of introducing that layer cold. run two probes and record results in `log.md`: (P1) does any `stage='load'` migration read the gateway cache (`bot.guilds`, `bot.get_guild`, cached members) rather than an HTTP `fetch_*`; (P2) does every scheduler task park on a `config.wait_for_*` or `bot.wait_until_ready()` gate before touching config or discord. no production code changes beyond what is strictly needed to make the path observable.
**dod:** a test fails if `sync_commands()` stops being called on the production path; both probes answered with evidence recorded in `log.md`; assertions are per layer, not a bare no-exception smoke test; full suite green via `uv run python scripts/run_tests.py`
**merge gate:** none

---

### phase 1 - async entry point and shutdown

**scope:** replace `bot.run(token)` with `asyncio.run(_main())`, where `_main()` uses `async with bot:` and still calls `await bot.start(token)`. rewrite `_shutdown()` and `_graceful_shutdown()` for that shape: return out of `_main()` and exit outside the loop rather than calling `loop.stop()` plus `sys.exit()` from inside a coroutine. own SIGTERM registration explicitly, since `bot.run()` currently installs its own handler that `_do_ready_init` then overwrites. define the TEST_MODE exit point for the new shape. the ordering inside `_do_ready_init` is deliberately left untouched; this phase is a pure refactor whose only job is to make the entry point ours.
**dod:** phase 0's tests pass unchanged; TEST_MODE still exits cleanly with code 0; SIGTERM still drains the scheduler and closes the db; demonstrated against a mocked connect, since a live gateway run needs explicit permission under rule #2. pivot: if `asyncio.run` plus `async with bot:` cannot express the existing TEST_MODE and SIGTERM semantics, stop and keep `bot.run()`, narrowing the plan to phase 3 only
**merge gate:** phase 0 closed

---

### phase 2 - initialize before the gateway opens

**scope:** set `auto_sync_commands=False` on the Bot. split `start()` into `await bot.login(token)` placed early, right after `_check_deps()`, where it acts as a precondition check that also creates the aiohttp session, and `await bot.connect()` placed last. between the two, move `init_database()`, `config.on_load()` including its load-stage migrations, `loader.load_base` and `load_all`, `scheduler.start_all()`, and `start_bridge_task()`, then call `await bot.sync_commands()` immediately before connecting. shrink `on_ready` to `config.on_ready()`, `_restore_wiki_views()`, the sentinel, and `_bot_initialized`. fix the `bot._bridge_started` guard recorded in `bugs.md:44`, which becomes load-bearing the moment bridge start leaves `on_ready`. record the pre-connect failure contract: with no gateway and possibly no error webhook yet, an early failure exits non-zero with a stderr message rather than continuing. guard every remaining unguarded statement in the startup path.
**dod:** no application command is registered on discord before initialization completes, demonstrated by the phase 0 test asserting sync happens before connect; `on_ready` contains only the four named items; `_bridge_started` actually prevents a second start; a deliberately failed startup step exits non-zero instead of leaving a half-initialized bot running. pivot: if a moved step turns out to need the gateway cache, it stays in `on_ready` and the goal narrows rather than forcing the move
**merge gate:** phase 1 closed; P1 from phase 0 answered clean

---

### phase 3 - gates, hardening, docs

**scope:** add non-blocking readiness checks to `before_invoke` and the four `@bot.listen()` handlers: a stage `is_set()` test that either responds with an explicit "still starting" message or drops with a warning, never an unbounded `await`, so the 3-second ack deadline is never at risk. these are insurance against future drift rather than a fix, since phase 2 closes the window structurally. add an explicit httpx timeout to `WikiClient`. decide `drain_migrations()`: either wire it into the migration runner or delete it along with its tests, recording which and why. write the startup-sequence section in `docs/architecture.md` covering the pre-connect and post-connect split and the reason each step sits where it does. close `docs/to-do.md:75`, referencing this plan as the trace it asked for, and fold in the related nits at `to-do.md:72`, `bugs.md:44`, and `bugs.md:50`.
**dod:** no handler reads `config.valid_guilds` or `config.guild()` without a preceding non-blocking check; a test asserts a command invoked before load completes gets an explicit response rather than a timeout; `docs/architecture.md` describes the sequence accurately enough to place a new startup step without reading the code; full suite green
**merge gate:** phase 2 closed

---

## status

| phase | status |
|---|---|
| 0 - observable production path | not started |
| 1 - async entry point and shutdown | not started |
| 2 - initialize before the gateway opens | not started |
| 3 - gates, hardening, docs | not started |
