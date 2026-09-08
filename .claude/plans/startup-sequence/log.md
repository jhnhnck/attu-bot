# log - startup sequence

(phase starts, retros, and revision summaries; chronological)

## 2026-09-07 - plan created

drafted, pre-mortemed, and revised in one session. the draft assumed `bot.start()` was the only entry point; reading pycord's api during review found `login()` and `connect()` are separable, that `login()` creates the aiohttp session and populates `bot.user`, and that `async with bot:` rebinds `_ready` to the running loop. that redesign is what makes pre-connect command sync possible, which removes the `/ping` bug class structurally rather than defensively. see `pre-mortem.md` for the risks it retired.

motivating investigation, recorded here so phase 0 does not have to rediscover it:

- the tested ready path and the production ready path diverge at the `test_mode` guard in `_do_ready_init`; `test_mode=False` appears in no integration test, and `test_sync_commands_not_called_in_test_mode` asserts the divergence. everything after that guard - wiki restore, scheduler, bridge, sigterm handler, sentinel, command sync - has no coverage, which is why `9d9bc68` shipped green
- `before_invoke` and the four `@bot.listen()` handlers have no readiness gate, while all ten background tasks correctly use `config.wait_for_*`; `_bot_initialized` gates nothing and is read only by `/bridge/health`
- `config.valid_guilds` is `[]` until `load_guild()` runs inside `on_load()`, so every message event is dropped at debug level during the init window
- `stage='load'` migrations run after the connect-time command sync, so commands are invocable against an unmigrated database
- `add_signal_handler` and `sync_commands` sit outside any try block; pycord's `_run_event` swallows exceptions into `on_error`, so a failure there leaves the bot running and half-initialized with no crash
- the docker healthcheck tests `/tmp/bot-ready`, written five statements before `sync_commands()`
- `drain_migrations()` is dead code; no manifest declares `migrations=`, so it is unused surface rather than a live no-op
- no startup-sequence document exists in `docs/`; `architecture.md` is a file/role table, and the only ordering statement was an in-code comment that had drifted
