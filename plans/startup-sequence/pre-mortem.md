# pre-mortem - startup sequence

**bottom line:** proceed with revisions

run against the initial draft on 2026-09-07. the draft assumed `bot.start()` was the only entry point available and that `config.on_ready()` was the sole reason work had to stay post-connect. reviewing pycord's actual api during the revision pass changed the design materially: `login()` and `connect()` are separable, `login()` creates the aiohttp session and populates `bot.user`, and `async with bot:` rebinds `_ready` to the running loop. the risks below are stated against the final plan, with the ones the redesign retired marked as such.

### risks

- [high] premise - `config.on_load()` runs `stage='load'` migrations and moves ahead of `connect()`; a migration that reads the gateway cache (`bot.guilds`, `bot.get_guild`, cached members) rather than an HTTP `fetch_*` silently breaks, since post-login there is a token and a session but no cache · probe: P1 in phase 0 - grep `nova_core/client/migrations.py` for cache reads and cross-reference each hit against its `@migration(..., stage=)` tag
- [high] premise - `scheduler.start_all()` moves pre-connect, so every task starts before the gateway exists; a task that touches config or discord before parking on its `config.wait_for_*` or `bot.wait_until_ready()` gate will misbehave · probe: P2 in phase 0 - read all ten task entrypoints and confirm each awaits its gate as the first statement
- [medium] premise - `config.on_ready()` was nearly moved pre-connect on the strength of `bot.user.id` being available after login; it also calls `bot.get_guild()` and is followed by `stage='ready'` migrations carrying an explicit `# bot cache is populated by this point` comment · mitigation: it stays post-connect by decision, recorded in constraints; no probe needed
- [medium] operational - `bugs.md:44` records that the `bot._bridge_started` duplicate-start guard is always False in normal operation and is "functionally safe because `on_ready.has_run` prevents re-entry"; moving `start_bridge_task()` out of `on_ready` deletes exactly that safety argument · mitigation: the guard fix is pulled into phase 2 alongside the move rather than deferred
- [medium] scope - the original phase 1 bundled the async entry rewrite, the shutdown and signal rewrite, the step reordering, sentinel reordering, and statement guarding · mitigation: split into phase 1 (entry point and shutdown, ordering untouched) and phase 2 (the move), so the subtlest change is verifiable on its own against phase 0
- [medium] operational - the draft's phase 1 dod required a live gateway run to demonstrate `/ping` and SIGTERM, which AGENTS.md rule #2 gates behind explicit permission · mitigation: dod reworded to a mocked connect; a live run is an explicitly requested step if wanted
- [medium] operational - `attu_logging.set_webhook_url()` is set after `config.on_load()`, and `to-do.md:72` already notes failures before that line silently no-op the error webhook; moving init pre-connect makes it worse because there is no gateway either, so an early failure has no discord reporting path at all · mitigation: phase 2 records an explicit pre-connect failure contract - exit non-zero with a stderr message
- [low] premise - phase 3's gates were load-bearing in the draft; after phase 2 they guard a window that no longer exists, so their justification is future drift rather than a live bug · mitigation: kept, but scoped as non-blocking `is_set()` checks and described honestly as insurance; reasonable to drop without weakening the plan
- [low] operational - with init moved ahead of the gateway, a slow migration leaves the bot fully offline rather than online and degraded · mitigation: recorded as intended behavior in accepted risks so it is not later mistaken for a regression
- [retired] premise - `bot` is constructed at module import outside any loop, so `bot.wait_until_ready()` from a pre-connect task risked binding `_ready` to the wrong loop · retired by construction: `async with bot:` recreates `_ready` and reassigns `loop`, `http.loop`, and `_connection.loop` to the running loop
- [retired] dependency - the draft relied on the connect-time auto-sync being correct and idempotent on reconnect · retired by design: `auto_sync_commands=False` plus one explicit pre-connect sync removes the connect-time sync entirely, which is also the mechanism that deleted `/ping`

### walking-skeleton check

phase 0 is a test rather than product wiring, which is acceptable here because the thing under change *is* the startup wiring; a test threading config, mongo, loader, scheduler, bridge, and command sync genuinely is the thinnest end-to-end slice.

two gaps found in the draft, both folded in. first, phase 3 added gates to command and event ingress, a layer phase 0 never touched, so it added a layer late rather than replacing a stub; phase 0 now asserts current ingress behavior so phase 3 flips assertions. second, phase 0's dod said only that startup completes, which is a smoke test and would not catch a step silently skipped; it now asserts per layer.

### phase-order revisions

| original | proposed | reason |
|---|---|---|
| 0. observable production path | 0. observable production path, plus P1/P2 probes and ingress stubs | both probes gate whether phase 2 is possible at all, and the stubs close the walking-skeleton gap |
| 1. move work before the connect | 1. async entry point and shutdown, ordering unchanged | pure refactor, independently verifiable; isolates the subtlest change from the reordering |
| - | 2. initialize before the gateway opens | the move lands against an entry point already proven stable; absorbs the `_bridge_started` fix |
| 2. close the gaps and write it down | 3. gates, hardening, docs | unchanged in position; gates become non-blocking checks and are rescoped as insurance |

### definition-of-done additions

- phase 0 - both probes answered with evidence in `log.md`; per-layer assertions rather than no-exception; pivot criterion if P1 finds a load-stage migration reading the cache
- phase 1 - walking-skeleton check via phase 0 green with ordering unchanged; mocked-connect demonstration rather than a live run; pivot criterion back to `bot.run()` if the semantics cannot be expressed
- phase 2 - `_bridge_started` fixed; pre-connect failure contract recorded; pivot criterion that a gateway-dependent step stays in `on_ready`
- phase 3 - gate proven non-blocking by a test; docs section reviewed against the code by reading the sequence top to bottom
